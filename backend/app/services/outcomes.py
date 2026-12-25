"""决策-结果闭环账本（outcomes analysis）。

借鉴 TradingAgents 的 pending→resolved 决策日志生命周期，全部确定性代码：
1. 每次决策落库时写一条 pending 结果条目（幂等，decision_id 为键）；
2. 任意后续运行调用 resolve_pending()：对「as-of + 持有期」已有价格数据的
   条目，用 point-in-time 价格解算——组合实现收益、vs 等权/60·40 基准 α、
   逐观点方向命中、桶立场方向命中、宏观象限命中；行情修订后按新价格重算；
3. JSON 原子写（tmp + os.replace），不因未到期而删除 pending；超出 MAX_ENTRIES 才淘汰最早的；
4. backfill_from_backtest() 用 walk-forward 回测的逐期决策回填全历史；页面上的命中率
   只统计这一份固定样本，访客自己跑的决策照常入账、到期解算，但不进统计。

这满足 V3 第 7.4 节 outcomes analysis / 运行时监控「信号命中率」维度
（SR 2026-02 三项核心能力之一）。无任何 LLM 参与。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows 退化为进程内线程锁
    fcntl = None

import numpy as np
import pandas as pd

from ..domain import universe
from ..domain.market_data import _prices, trading_dates
from ..domain.stance import (
    STANCE_5_TIER,
    STANCE_NEUTRAL,
    resolve_bucket_stances,
    stance_direction,
)
from ..domain.versioning import result_cache_key
from ..schemas.config import AllocationConfig
from ..schemas.decision import DecisionRecord
from . import store

ROOT = Path(__file__).resolve().parents[3]
OUTCOMES_PATH = ROOT / "data" / "runs" / "outcomes.json"
_OUTCOMES_THREAD_LOCK = threading.RLock()

HORIZON_DAYS = 21  # 结果解算持有期（约一个月）
# 账本每次决策都要整份读写；公网演示时防止无限增长
MAX_ENTRIES = int(os.getenv("AIC_MAX_OUTCOME_ENTRIES", "2000"))

# 象限 → 受益资产桶（与 signals.REGIME_TILTS 的正向腿一致）
REGIME_FAVORED = {
    "复苏": ["cn_equity", "commodity"],
    "过热": ["commodity"],
    "滞胀": ["commodity"],
    "衰退": ["cn_bond", "foreign_bond"],
}


@contextmanager
def _outcomes_lock():
    """串行化账本 read-modify-replace；Unix 下同时覆盖多进程写者。"""
    lock_path = OUTCOMES_PATH.with_name(f"{OUTCOMES_PATH.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _OUTCOMES_THREAD_LOCK:
        with lock_path.open("a+b") as lock_file:
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _atomic_write(path: Path, payload: dict) -> None:
    store.atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=1))


def _load() -> dict:
    """读账本（调用方持锁）。文件损坏时改名留证再从空账本开始，绝不静默覆盖。

    整份能读、个别条目坏了就只跳过那几条：一条坏数据不该让命中率页面和决策运行一直报错。
    """
    log = logging.getLogger(__name__)
    try:
        data = json.loads(OUTCOMES_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            bad = [key for key, entry in data["entries"].items() if not _is_readable(entry)]
            for key in bad:
                del data["entries"][key]
            if bad:
                log.warning("结果账本有 %d 条读不懂，已跳过：%s", len(bad), "、".join(bad[:3]))
            return data
    except FileNotFoundError:
        return {"entries": {}}
    except (ValueError, RecursionError):  # 不是合法 JSON 或 UTF-8，或嵌套过深
        pass
    kept = OUTCOMES_PATH.with_name(f"{OUTCOMES_PATH.name}.corrupt")
    os.replace(OUTCOMES_PATH, kept)
    log.warning("结果账本损坏，已另存为 %s 并重新开始", kept.name)
    return {"entries": {}}


def _is_readable(entry: object) -> bool:
    """解算或统计必须用到的字段都在、类型都对。旧条目缺立场、依据、模式不算坏。"""
    if not isinstance(entry, dict):
        return False
    needed = {"decision_id": str, "scenario_id": str, "asof": str}
    needed |= ({"alpha_vs_equal": (int, float), "alpha_vs_6040": (int, float)}
               if entry.get("status") == "resolved" else {"target_weights": dict, "views": list})
    return all(isinstance(entry.get(key), kind) for key, kind in needed.items())


def _trim(entries: dict[str, dict]) -> None:
    """超出上限时淘汰最早写入的交互决策；回测回填的逐期决策是命中率的主体，始终保留。"""
    excess = len(entries) - MAX_ENTRIES
    if excess > 0:
        for key in [k for k, e in entries.items() if e.get("mode") != "backtest"][:excess]:
            del entries[key]


def _bench_weights() -> dict[str, dict[str, float]]:
    eq = [a for a in universe.risky_asset_ids()
          if universe.class_of_bucket()[universe.bucket_of()[a]] == "equity"]
    bd = [a for a in universe.risky_asset_ids()
          if universe.class_of_bucket()[universe.bucket_of()[a]] == "bond"]
    risky = universe.risky_asset_ids()
    return {
        "bm_equal": {a: 1.0 / len(risky) for a in risky},
        "bm_6040": {**{a: 0.6 / len(eq) for a in eq}, **{a: 0.4 / len(bd) for a in bd}},
    }


def _period_return(weights: dict[str, float], start: pd.Timestamp, end: pd.Timestamp,
                   prices: pd.DataFrame) -> float:
    rel = prices.loc[end] / prices.loc[start]
    return float(sum(w * (float(rel[a]) - 1.0) for a, w in weights.items()))


def _view_tilt_sign(view: dict, pi: dict[str, float]) -> int:
    """观点方向 = 信号倾斜的方向；旧记录没有落库倾斜时用 Q − P·π 反推。"""
    tilt = view.get("tilt")
    if tilt is None:
        tilt = view["Q"] - sum(w * pi.get(a, 0.0) for a, w in view["P"].items())
    return 1 if tilt > 0 else (-1 if tilt < 0 else 0)


def _record_bucket_stances(record: DecisionRecord) -> dict[str, str]:
    """兼容旧 DecisionRecord：缺失立场时由同一中央规则从落库权重补齐。"""
    prior = universe.aggregate_to_buckets(record.prior.w_strategic)
    return resolve_bucket_stances(
        record.bucket_stances,
        prior,
        record.bucket_weights,
        universe.bucket_ids(),
    )


def make_pending(record: DecisionRecord) -> dict:
    """从 DecisionRecord 提取解算所需的最小快照（不依赖记录文件长期存在）。"""
    clock_sig = next((s for s in record.signals_by_id.values() if s.method == "clock"), None)
    regime = None
    if clock_sig is not None and clock_sig.view_type != "abstain":
        regime = clock_sig.values.get("regime")
    return {
        "decision_id": record.decision_id,
        "scenario_id": record.scenario_id,
        "mode": record.mode,
        "asof": record.asof[:10],
        "basis": record.basis,
        "status": "pending",
        "target_weights": record.target_weights,
        "bucket_stances": _record_bucket_stances(record),
        "regime": regime,
        "views": [
            {"view_id": v["view_id"],
             "method": record.signals_by_id[v["source_signal_ids"][0]].method
             if v["source_signal_ids"] and v["source_signal_ids"][0] in record.signals_by_id
             else "unknown",
             "P": v["P"], "Q": v["Q"], "lambda": v.get("lambda", 0.0),
             "tilt_sign": _view_tilt_sign(v, record.prior.pi)}
            for v in record.bl_inputs["views"]
        ],
    }


def _put(entries: dict[str, dict], snapshot: dict) -> str:
    """写入一条决策快照，返回 added / updated / unchanged。

    已有条目不重复写；但它若是旧引擎口径或修订前的数据算的，权重和立场都已过时，
    换成新快照重新等待解算，否则新旧两种口径会混在同一个命中率里。
    """
    entry = entries.get(snapshot["decision_id"])
    if entry is None or entry.get("basis") != snapshot["basis"]:
        entries[snapshot["decision_id"]] = snapshot
        return "added" if entry is None else "updated"
    return "updated" if _merge_snapshot_stances(entry, snapshot) else "unchanged"


def _merge_snapshot_stances(entry: dict, snapshot: dict) -> bool:
    """保留账本已有桶，并从确定性快照补齐旧/部分立场字段。"""
    current = entry.get("bucket_stances") or {}
    completed = {**snapshot["bucket_stances"], **current}
    if completed == current:
        return False
    entry["bucket_stances"] = completed
    return True


def store_pending(record: DecisionRecord) -> None:
    """决策落库后追加 pending 条目（幂等：同一依据的条目已存在即跳过，不覆盖已解算结果）。"""
    snapshot = make_pending(record)
    with _outcomes_lock():
        data = _load()
        if _put(data["entries"], snapshot) != "unchanged":
            _trim(data["entries"])
            _atomic_write(OUTCOMES_PATH, data)


def _bucket_stance_hits(entry: dict, rel: pd.Series, benchmark_return: float) -> list[dict]:
    """按最终桶立场检验未来方向；中性不计分，零超额严格不算命中。"""
    hits = []
    for bucket, stance in entry.get("bucket_stances", {}).items():
        direction = stance_direction(stance)
        if stance == STANCE_NEUTRAL or direction == 0:
            continue
        members = universe.assets_in_bucket(bucket)
        if not members or any(asset not in rel.index for asset in members):
            continue
        bucket_return = float(np.mean([float(rel[asset]) for asset in members]))
        realized_excess = bucket_return - benchmark_return
        hits.append({
            "bucket": bucket,
            "stance": stance,
            "stance_direction": direction,
            "realized_excess": round(realized_excess, 5),
            "hit": direction * realized_excess > 0,
        })
    return hits


def _price_version(prices: pd.DataFrame) -> str:
    """价格面板的内容摘要：解算过的条目凭它看出行情后来有没有修订。"""
    days = prices.index.to_numpy("datetime64[D]").astype("<i8")
    return hashlib.sha256(days.tobytes() + prices.to_numpy("<f8").tobytes()).hexdigest()[:16]


def _resolve_entry(entry: dict, prices: pd.DataFrame,
                   dates: pd.DatetimeIndex) -> dict | None:
    """条目到期则解算；没到期或首尾缺价返回 None（保持 pending）。

    按 as-of 当天收盘建仓。as-of 是休市日就等到下一个交易日：周末公布的宏观数据已经用进
    决策，不能倒回周五收盘去买。
    """
    idx = dates.searchsorted(pd.Timestamp(entry["asof"]), side="left")
    if idx + HORIZON_DAYS >= len(dates):
        return None
    start, end = dates[idx], dates[idx + HORIZON_DAYS]
    if not (prices.loc[[start, end]] > 0).to_numpy().all():
        return None

    port = _period_return(entry["target_weights"], start, end, prices)
    bench = {name: _period_return(w, start, end, prices)
             for name, w in _bench_weights().items()}

    # 逐观点方向命中：P 加权实现收益（绝对观点减等权基准）符号 vs 观点倾斜符号
    rel = prices.loc[end] / prices.loc[start] - 1.0
    view_hits = []
    for v in entry["views"]:
        if v["tilt_sign"] == 0 or v.get("lambda", 0.0) == 0.0:
            continue  # 未采纳/中性观点不计命中
        p_ret = float(sum(w * float(rel[a]) for a, w in v["P"].items()))
        p_sum = sum(v["P"].values())
        realized = p_ret - p_sum * bench["bm_equal"]  # 绝对观点做超额，相对观点 p_sum≈0 不变
        hit = realized * v["tilt_sign"] > 0  # 零超额不算命中，与桶立场同一口径
        view_hits.append({"view_id": v["view_id"], "method": v["method"],
                          "tilt_sign": v["tilt_sign"],
                          "realized_excess": round(realized, 5), "hit": hit})

    regime_hit = None
    if entry.get("regime") in REGIME_FAVORED:
        favored = [a for b in REGIME_FAVORED[entry["regime"]]
                   for a in universe.assets_in_bucket(b)]
        favored_ret = float(np.mean([float(rel[a]) for a in favored]))
        regime_hit = favored_ret > bench["bm_equal"]

    bucket_stance_hits = _bucket_stance_hits(entry, rel, bench["bm_equal"])

    # α 用落库的两个数相减：各自四舍五入会让“收益减基准”和 α 差 0.1 个基点
    realized_return = round(port, 5)
    benchmarks = {k: round(v, 5) for k, v in bench.items()}
    return {
        **entry,
        "status": "resolved",
        "resolved_span": {"start": start.date().isoformat(), "end": end.date().isoformat()},
        "realized_return": realized_return,
        "benchmark_returns": benchmarks,
        "alpha_vs_equal": round(realized_return - benchmarks["bm_equal"], 5),
        "alpha_vs_6040": round(realized_return - benchmarks["bm_6040"], 5),
        "view_hits": view_hits,
        "bucket_stance_hits": bucket_stance_hits,
        "regime_hit": regime_hit,
    }


def _enrich_resolved_stance_hits(entry: dict, prices: pd.DataFrame) -> bool:
    """为旧 resolved 条目补算立场命中；无法可靠重算时保持原样。"""
    if "bucket_stance_hits" in entry or not entry.get("bucket_stances"):
        return False
    span = entry.get("resolved_span")
    if not isinstance(span, dict) or not span.get("start") or not span.get("end"):
        return False
    try:
        start, end = pd.Timestamp(span["start"]), pd.Timestamp(span["end"])
        rel = prices.loc[end] / prices.loc[start] - 1.0
        benchmark_return = _period_return(_bench_weights()["bm_equal"], start, end, prices)
    except (KeyError, TypeError, ValueError):
        return False
    entry["bucket_stance_hits"] = _bucket_stance_hits(entry, rel, benchmark_return)
    return True


def resolve_pending() -> int:
    """解算所有到期条目，返回解算数量。幂等：已 resolved 的不重算，除非行情修订过。"""
    prices = _prices()
    dates = trading_dates()
    version = _price_version(prices)
    with _outcomes_lock():
        data = _load()
        resolved = 0
        changed = False
        for did, entry in data["entries"].items():
            if entry.get("status") not in ("pending", "resolved"):
                continue
            if entry["status"] == "resolved" and entry.get("price_version", version) == version:
                changed = _enrich_resolved_stance_hits(entry, prices) or changed
                continue
            result = _resolve_entry(entry, prices, dates)
            if result is None:
                result = {**entry, "status": "pending"}
            else:
                result["price_version"] = version
                resolved += 1
            if result != entry:
                data["entries"][did] = result
                changed = True
        if changed:
            _atomic_write(OUTCOMES_PATH, data)
    return resolved


_history: dict[str, list[dict]] = {}


def _backtest_history(config: AllocationConfig) -> list[dict]:
    """回测逐期决策的快照。整段要跑几十次引擎：算过一次就记住，同时到的请求只算一次。"""
    from ..domain.backtest import _rebalance_dates
    from ..domain.pipeline import run_decision_cached

    key = result_cache_key("history", config.fingerprint_payload())
    known = _history.get(key)
    if known is not None:
        return known
    with store.SHARED.turn():
        known = _history.get(key)
        if known is None:
            known = [make_pending(run_decision_cached("backtest", d.date().isoformat(), config,
                                                      mode="backtest"))
                     for d in _rebalance_dates(config.rebalance)]
            _history.clear()
            _history[key] = known
    return known


def backfill_from_backtest(config: AllocationConfig) -> int:
    """用回测逐期决策回填结果账本（首版即得全历史命中率）。"""
    snapshots = _backtest_history(config)

    # 快照计算不占锁；只在 fresh load 后合并与原子替换，避免覆盖并发新增条目。
    with _outcomes_lock():
        data = _load()
        entries = data["entries"]
        results = [_put(entries, snapshot) for snapshot in snapshots]
        # 默认参数变过之后，旧参数的逐期条目不再属于这份样本
        current = {snapshot["decision_id"] for snapshot in snapshots}
        dropped = [k for k, e in entries.items() if e.get("mode") == "backtest" and k not in current]
        for key in dropped:
            del entries[key]
        if dropped or set(results) - {"unchanged"}:
            _atomic_write(OUTCOMES_PATH, data)

    # 不在持锁区递归取锁；resolve_pending 会自行 fresh load 并锁住完整 RMW。
    resolve_pending()
    return results.count("added")


def summarize(mode: str | None = None, asof: str | None = None) -> dict:
    """聚合统计：整体与分方法命中率、平均 α、象限命中率。

    mode 只统计一类决策。asof 只看到那一天：之后才做的决策不计，之后才到期的算待解算，
    历史情景因此不会用当时还不知道的结果评价自己。
    """
    with _outcomes_lock():
        entries = [e for e in _load()["entries"].values()
                   if (mode is None or e.get("mode") == mode)
                   and (asof is None or e["asof"] <= asof)]
    resolved, pending = [], []
    for e in entries:
        end = (e.get("resolved_span") or {}).get("end")
        if e.get("status") == "resolved" and (asof is None or (end and end <= asof)):
            resolved.append(e)
        elif e.get("status") in ("pending", "resolved"):
            pending.append(e)

    method_stats: dict[str, dict] = {}
    for e in resolved:
        for h in e.get("view_hits", []):
            s = method_stats.setdefault(h["method"], {"hits": 0, "total": 0})
            s["total"] += 1
            s["hits"] += 1 if h["hit"] else 0
    for s in method_stats.values():
        s["hit_rate"] = round(s["hits"] / s["total"], 4) if s["total"] else None

    stance_stats = {
        stance: {"hits": 0, "total": 0, "hit_rate": None}
        for stance in STANCE_5_TIER
    }
    stance_hits = 0
    stance_total = 0
    for entry in resolved:
        for result in entry.get("bucket_stance_hits", []):
            stance = result.get("stance")
            if stance not in stance_stats or stance == STANCE_NEUTRAL:
                continue
            stance_stats[stance]["total"] += 1
            stance_stats[stance]["hits"] += 1 if result.get("hit") else 0
            stance_total += 1
            stance_hits += 1 if result.get("hit") else 0
    for stats in stance_stats.values():
        stats["hit_rate"] = round(stats["hits"] / stats["total"], 4) \
            if stats["total"] else None

    regime_calls = [e for e in resolved if e.get("regime_hit") is not None]
    alphas_eq = [e["alpha_vs_equal"] for e in resolved]
    alphas_6040 = [e["alpha_vs_6040"] for e in resolved]
    return {
        "horizon_days": HORIZON_DAYS,
        "resolved_count": len(resolved),
        "pending_count": len(pending),
        "avg_alpha_vs_equal": round(float(np.mean(alphas_eq)), 5) if alphas_eq else None,
        "avg_alpha_vs_6040": round(float(np.mean(alphas_6040)), 5) if alphas_6040 else None,
        "alpha_win_rate_vs_equal": round(float(np.mean([a > 0 for a in alphas_eq])), 4)
        if alphas_eq else None,
        "method_hit_rates": method_stats,
        "stance_hit_rates": stance_stats,
        "bucket_stance_hit_rate": round(stance_hits / stance_total, 4)
        if stance_total else None,
        "regime_hit_rate": round(float(np.mean([e["regime_hit"] for e in regime_calls])), 4)
        if regime_calls else None,
        "regime_calls": len(regime_calls),
        # price_version 是整张面板的摘要，会随 as-of 之后的数据变，只留在账本里
        "entries": [{k: v for k, v in e.items() if k != "price_version"}
                    for e in sorted(resolved, key=lambda e: e["asof"], reverse=True)[:24]],
        "pending": [{"decision_id": e["decision_id"], "asof": e["asof"],
                     "scenario_id": e["scenario_id"]} for e in pending],
        "note": f"持有期 {HORIZON_DAYS} 个交易日，α 未扣交易成本；观点命中 = P 加权超额收益方向 vs 观点倾斜方向；"
                "桶立场命中 = 桶内资产等权超额收益方向 vs 最终立场方向（中性不计）；"
                "全部由确定性代码从 point-in-time 价格解算。",
    }

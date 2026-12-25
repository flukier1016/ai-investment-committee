"""不可变 DecisionRecord 存储（结构清晰的本地 JSON）。

每次运行落一个只写一次的 JSON 文件；decision_id 由输入指纹派生，相同输入幂等。
历史数据被修订或引擎口径升级后，同一编号会算出另一份结果：编号改指新结果，
旧记录改名为 superseded_*.json 留档，不就地改写，也不再当成当前结果返回。
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from collections.abc import Callable
from pathlib import Path

from ..schemas.decision import DecisionRecord

ROOT = Path(__file__).resolve().parents[3]
RUNS = ROOT / "data" / "runs"
# 存储上限：公网演示时防止有人换着参数反复运行把磁盘写满；超出后淘汰最早写入的文件
MAX_RECORDS = int(os.getenv("AIC_MAX_DECISION_RECORDS", "1000"))
MAX_DERIVED = int(os.getenv("AIC_MAX_DERIVED_RESULTS", "100"))  # 回测、日更缓存和留档各自的上限
# 编号直接拼进文件名：只放行自己生成的格式，长度留足又不超过文件系统上限
DECISION_ID = re.compile(r"dec_[A-Za-z0-9_-]{1,120}")

_derived_lock = threading.Lock()
_derived_queue = threading.BoundedSemaphore(8)  # 正在算和排队等的请求合计；再多就请对方稍后重试
_index_rows: dict[Path, tuple[int, dict]] = {}


class DecisionIdCollision(ValueError):
    """同一编号下已有另一组输入或参数的记录。"""


class Busy(RuntimeError):
    """派生结果的重算队列已满。"""


def _path(decision_id: str) -> Path:
    return RUNS / f"{decision_id}.json"


def _identity(record: DecisionRecord) -> tuple:
    return record.scenario_id, record.asof[:10], record.input_fingerprint, record.config


def save(record: DecisionRecord) -> DecisionRecord:
    RUNS.mkdir(parents=True, exist_ok=True)
    path = _path(record.decision_id)
    if path.exists():  # 不可变：已存在即返回原记录
        try:
            stored = DecisionRecord.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            pass  # 并发半写残留：用本次（确定性相同的）记录原子覆盖
        else:
            # 编号只含摘要前缀，返回前核对全量：绝不把别的参数算出的结果当成这次的
            if _identity(stored) != _identity(record):
                raise DecisionIdCollision(f"编号 {record.decision_id} 已被另一组输入或参数占用")
            if stored.basis == record.basis:
                return stored
            _set_aside(path, stored)
    _evict_oldest("dec_*.json", MAX_RECORDS)
    # 原子写（唯一临时名 + os.replace）：并发请求写同一决策时，
    # 读者永远只能看到完整文件，不会读到半写状态（CI 并发曾暴露此竞态）
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(record.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return record


def _set_aside(path: Path, stored: DecisionRecord) -> None:
    """旧依据算出的记录改名留档；并发请求可能已经先挪走了它。"""
    _evict_oldest("superseded_*.json", MAX_DERIVED)
    try:
        os.replace(path, path.with_name(f"superseded_{stored.decision_id}_{stored.basis}.json"))
    except FileNotFoundError:
        pass


def _mtime(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:  # 并发淘汰：排在最前，再删一次也无妨
        return 0


def _evict_oldest(pattern: str, limit: int) -> None:
    """写入新文件前，若已达到上限，按写入时间淘汰最早的，给新文件腾出位置。"""
    files = list(RUNS.glob(pattern))
    excess = len(files) - limit + 1
    if excess <= 0:
        return
    for p in sorted(files, key=_mtime)[:excess]:
        p.unlink(missing_ok=True)


def get(decision_id: str) -> DecisionRecord | None:
    if not DECISION_ID.fullmatch(decision_id):
        return None
    path = _path(decision_id)
    if not path.exists():
        return None
    return DecisionRecord.model_validate_json(path.read_text(encoding="utf-8"))


def count() -> int:
    return sum(1 for _ in RUNS.glob("dec_*.json"))


def _index_row(path: Path) -> dict | None:
    """索引只需要每份记录的几个字段；记录不可变，按修改时间记住上次读到的结果。"""
    stamp = _mtime(path)
    known = _index_rows.get(path)
    if known and known[0] == stamp:
        return known[1]
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        row = {
            "decision_id": d["decision_id"], "asof": d["asof"],
            "scenario_id": d["scenario_id"], "created_at": d["created_at"],
            "conclusion": d["conclusion"],
            "class_weights": d["class_weights"],
            "guardrails_triggered": sum(1 for a in d["guardrail_actions"] if a["triggered"]),
        }
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError):
        return None
    _index_rows[path] = (stamp, row)
    return row


def list_index() -> list[dict]:
    RUNS.mkdir(parents=True, exist_ok=True)
    paths = sorted(RUNS.glob("dec_*.json"))
    for gone in set(_index_rows) - set(paths):
        _index_rows.pop(gone, None)
    rows = [row for path in paths if (row := _index_row(path)) is not None]
    return sorted(rows, key=lambda x: x["created_at"], reverse=True)


def derived(name: str, compute: Callable[[], dict]) -> dict:
    """派生结果（回测、日更）：有缓存直接返回，否则算一次并落盘。

    全量回测要占几秒 CPU，并发重算只会互相拖慢：同一时刻只算一个，
    排队的请求拿到锁后先看结果是否已经由别人算好；队伍太长直接拒绝，
    否则等待的请求会占满线程池，连健康检查都进不来。
    """
    cached = _read_json(name)
    if cached is not None:
        return cached
    if not _derived_queue.acquire(blocking=False):
        raise Busy("计算排队已满，请稍后再试")
    try:
        with _derived_lock:
            cached = _read_json(name)
            return cached if cached is not None else _write_json(name, compute())
    finally:
        _derived_queue.release()


def _read_json(name: str) -> dict | None:
    path = RUNS / f"{name}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        os.utime(path)  # 记下最近一次使用：淘汰时先清没人再看的
    except (FileNotFoundError, json.JSONDecodeError):  # 没有或损坏都重算
        return None
    return payload


def _write_json(name: str, payload: dict) -> dict:
    RUNS.mkdir(parents=True, exist_ok=True)
    path = RUNS / f"{name}.json"
    _evict_oldest(f"{name.split('_')[0]}_*.json", MAX_DERIVED)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return payload

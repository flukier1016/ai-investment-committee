"""Demo 数据装载与 point-in-time 切片。

决策引擎只能通过 MarketSlice 拿数据：切片按 as-of 截断，
宏观数据额外按 publish_date 过滤（发布日晚于 as-of 的数据不可见），
从结构上杜绝未来函数。切片自带输入指纹（sha256），进入 DecisionRecord。
回测、日更、周报和结果账本要算决策之后的损益，直接读价格面板，由各自按日期截断。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pandas as pd

from . import universe

ROOT = Path(__file__).resolve().parents[3]
DEMO = ROOT / "data" / "demo"


@lru_cache(maxsize=1)
def _prices() -> pd.DataFrame:
    return pd.read_csv(DEMO / "market_prices.csv", index_col=0, parse_dates=True)


@lru_cache(maxsize=1)
def _macro() -> pd.DataFrame:
    df = pd.read_csv(DEMO / "macro.csv")
    df["publish_date"] = pd.to_datetime(df["publish_date"])
    return df


@lru_cache(maxsize=1)
def _erp_inputs() -> pd.DataFrame:
    return pd.read_csv(DEMO / "erp_inputs.csv", index_col=0, parse_dates=True)


@lru_cache(maxsize=1)
def dataset_digest() -> str:
    """整套输入文件（行情、宏观、ERP、资产宇宙）的内容摘要，供派生结果缓存判断失效。"""
    digest = hashlib.sha256()
    for name in ("market_prices.csv", "macro.csv", "erp_inputs.csv", "assets.json"):
        digest.update(name.encode() + b"\0" + (DEMO / name).read_bytes() + b"\0")
    return digest.hexdigest()


MACRO_COLUMNS = {"macro:PMI_CN": "pmi_cn", "macro:CPI_CN": "cpi_yoy_cn"}
ERP_COLUMNS = {"fundamental:CSI300_EP": "csi300_ep", "yield:CGB10Y": "cgb10y_yield"}


@dataclass(frozen=True)
class MarketSlice:
    """as-of 时点可见的全部数据。"""

    asof: pd.Timestamp
    prices: pd.DataFrame      # 日频总回报指数，index<=asof
    macro: pd.DataFrame       # 月频宏观，publish_date<=asof
    erp: pd.DataFrame         # 日频 ERP 输入，index<=asof
    fingerprint: str          # 输入指纹

    def input_meta(self, data_id: str, source: str = "demo") -> dict:
        """hash 是整份切片的指纹前缀（与决策编号同源）；content_hash 只覆盖这一个数据集。"""
        return {"data_id": data_id, "source": source,
                "asof": self.asof.date().isoformat(),
                "hash": self.fingerprint[:16], "content_hash": self.content_hash(data_id)}

    def content_hash(self, data_id: str) -> str:
        """该数据集 as-of 可见内容的完整摘要：改动任何一天的历史都会变，未来数据不影响。

        只看内容不看名字：两个信号用不同名称引用同一份价格面板时，摘要相同。价格面板连同
        每项资产归在哪个桶、哪个大类一起算：改了归类，权重就不是原来那份了。
        """
        dates, values, labels = self._visible(data_id)
        digest = hashlib.sha256("\n".join(labels).encode() + b"\0")
        digest.update(pd.DatetimeIndex(dates).to_numpy("datetime64[D]").astype("<i8").tobytes())
        digest.update(values.to_numpy(dtype="<f8").tobytes())
        return digest.hexdigest()[:16]

    def _visible(self, data_id: str) -> tuple[pd.Index | pd.Series, pd.DataFrame, list[str]]:
        if data_id.startswith("px:"):
            buckets, classes = universe.bucket_of(), universe.class_of_bucket()
            return (self.prices.index, self.prices,
                    [f"{a}/{(b := buckets.get(a))}/{classes.get(b)}" for a in self.prices.columns])
        if data_id in MACRO_COLUMNS:
            return (self.macro["publish_date"], self.macro[[MACRO_COLUMNS[data_id]]],
                    self.macro["month"].astype(str).tolist())
        return self.erp.index, self.erp[[ERP_COLUMNS[data_id]]], []


def trading_dates() -> pd.DatetimeIndex:
    return _prices().index


MIN_HISTORY_ROWS = 300  # TSMOM 12-1 回看 + 协方差估计的最低可用历史


# ---- 类型化数据错误：类型数 = 引擎应做出的反应数 ----
# 借鉴 TradingAgents 0.3.0 的 data-access contract：调用方按类型决定
# 「整次中止 / 单信号弃权 / 稍后重试」，API 层统一回 400 并带上类型名。

class DataError(Exception):
    """数据层错误基类。"""


class NoDataError(DataError):
    """请求窗口内完全无数据（as-of 早于数据起点等）——核心输入缺失应整次中止。"""


class InsufficientHistoryError(DataError):
    """有数据但历史长度不满足估计窗口——核心输入不可用应整次中止。"""


class PriceGapError(DataError):
    """可见行情里有缺值或非正数——价格是核心输入，中止；绝不拿后面的价格去补。"""


class StaleDataError(DataError):
    """最新可见数据距 as-of 超过新鲜度阈值——接真实行情源后启用，目前不会抛出。"""


class ProviderNotConfiguredError(DataError):
    """请求了未配置的数据供应商——接真实行情源后启用，目前不会抛出。"""


def visible_prices(asof: str | pd.Timestamp) -> pd.DataFrame:
    """as-of 当天及以前的价格；历史不够引擎用、或者有缺值时抛 DataError。"""
    ts = pd.Timestamp(asof)
    px = _prices().loc[:ts]
    if px.empty:
        raise NoDataError(f"as-of {ts.date()} 早于数据起点")
    if len(px) < MIN_HISTORY_ROWS:
        raise InsufficientHistoryError(
            f"as-of {ts.date()} 可见历史仅 {len(px)} 个交易日，"
            f"少于引擎最低要求 {MIN_HISTORY_ROWS} 日（协方差与动量回看窗）")
    unusable = ~(px > 0)  # 缺值和非正数
    if unusable.to_numpy().any():
        day, asset = unusable.stack().idxmax()
        raise PriceGapError(f"{day.date()} 的 {asset} 没有可用价格")
    return px


def load_slice(asof: str | pd.Timestamp) -> MarketSlice:
    ts, px = pd.Timestamp(asof), visible_prices(asof)
    macro = _macro()
    macro_visible = macro[macro["publish_date"] <= ts].copy()
    erp = _erp_inputs().loc[:ts]
    # 防前视硬断言（不信任上游预过滤，V3 5.4 point-in-time 纪律的最后一道闸）
    assert px.index.max() <= ts, "价格切片含未来数据"
    assert erp.empty or erp.index.max() <= ts, "ERP 切片含未来数据"
    assert macro_visible.empty or macro_visible["publish_date"].max() <= ts, \
        "宏观切片含发布日晚于 as-of 的数据"
    digest = hashlib.sha256()
    digest.update(str(px.index[-1].date()).encode())
    digest.update(str(len(px)).encode())
    digest.update(json.dumps(px.iloc[-1].round(4).to_dict(), sort_keys=True).encode())
    if not macro_visible.empty:
        digest.update(json.dumps(macro_visible.iloc[-1].astype(str).to_dict(), sort_keys=True).encode())
    if not erp.empty:
        digest.update(json.dumps(erp.iloc[-1].round(6).to_dict(), sort_keys=True).encode())
    return MarketSlice(asof=ts, prices=px, macro=macro_visible, erp=erp,
                       fingerprint=digest.hexdigest())

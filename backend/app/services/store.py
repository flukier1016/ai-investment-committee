"""不可变 DecisionRecord 存储（结构清晰的本地 JSON）。

每次运行落一个只写一次的 JSON 文件；decision_id 由输入指纹派生，相同输入幂等。
历史数据被修订或引擎口径升级后，同一编号会算出另一份结果：编号改指新结果，
旧记录另存为 superseded_*.json 留档，也不再当成当前结果返回。
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows 退化为进程内线程锁
    fcntl = None

from ..schemas.decision import DecisionRecord

ROOT = Path(__file__).resolve().parents[3]
RUNS = ROOT / "data" / "runs"
# 存储上限：公网演示时防止有人换着参数反复运行把磁盘写满；超出后淘汰最早写入的文件
MAX_RECORDS = int(os.getenv("AIC_MAX_DECISION_RECORDS", "1000"))
MAX_DERIVED = int(os.getenv("AIC_MAX_DERIVED_RESULTS", "100"))  # 回测、日更缓存和留档各自的上限
# 编号直接拼进文件名：只放行自己生成的格式，长度留足又不超过文件系统上限
DECISION_ID = re.compile(r"dec_[A-Za-z0-9_-]{1,120}")

# 读一份坏文件可能遇到的错误：不是合法 JSON 或 UTF-8、少字段、类型不对、嵌套过深
DAMAGED = (ValueError, KeyError, TypeError, AttributeError, RecursionError)

_log = logging.getLogger(__name__)
_save_lock = threading.Lock()
_index_rows: dict[Path, tuple[int, dict]] = {}


class DecisionIdCollision(ValueError):
    """同一编号下已有另一组输入或参数的记录。"""


class Busy(RuntimeError):
    """派生结果的重算队列已满。"""


class Lane:
    """一条重算队列：同一时刻只算一个；正在算和排队等的合计超过上限就直接拒绝。

    全量回测要占几秒 CPU，并发重算只会互相拖慢；等的人太多会占满线程池，
    连别的页面都打不开。
    """

    def __init__(self, places: int) -> None:
        self._turn = threading.Lock()
        self._places = threading.BoundedSemaphore(places)

    @contextmanager
    def turn(self) -> Iterator[None]:
        if not self._places.acquire(blocking=False):
            raise Busy("计算排队已满，请稍后再试")
        try:
            with self._turn:
                yield
        finally:
            self._places.release()


# 各页面共用的默认结果单独排一队：有人连着提交自定义回测、逐个打开没落库的决策，
# 也挡不住别人打开总览和驾驶舱。三条合计要给其他页面留出工作线程（线程池共 40 个）
SHARED, CUSTOM, REPLAYS = Lane(16), Lane(6), Lane(8)


@contextmanager
def exclusive(path: Path, within: threading.Lock) -> Iterator[None]:
    """独占一份文件的“先读再写”：进程内靠线程锁，别的进程（命令行）靠旁边的 .lock 文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with within, path.with_name(f"{path.name}.lock").open("a+b") as lock_file:
        if fcntl is not None:
            fcntl.flock(lock_file, fcntl.LOCK_EX)  # 文件关闭时自动放开
        yield


def atomic_write(path: Path, text: str) -> None:
    """先写唯一命名的临时文件再整体替换：读者只会看到旧的或新的完整文件，不会看到半份。

    固定的临时名会被并发写者互相替换掉。写不进去（磁盘满、只读）时不留临时文件；
    进程被强杀留下的，一小时后由下一次写入清掉。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    for leftover in path.parent.glob("*.tmp"):
        if _mtime(leftover) < time.time_ns() - 3600 * 10**9:
            leftover.unlink(missing_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _path(decision_id: str) -> Path:
    return RUNS / f"{decision_id}.json"


def _identity(record: DecisionRecord) -> tuple:
    return record.scenario_id, record.asof[:10], record.input_fingerprint, record.config


def save(record: DecisionRecord) -> DecisionRecord:
    """落库并返回应当展示的那一份：同一决策已有记录时返回原记录。

    查和写在一把锁里：两个相同的请求同时进来，也只有一份记录，不会各回各的耗时。
    已有记录时不碰锁，卷变成只读也照样读得到原记录。
    """
    path = _path(record.decision_id)
    stored = _same_decision(path, record)
    if stored is not None and stored.basis == record.basis:
        return stored
    with exclusive(RUNS / "records", _save_lock):
        stored = _same_decision(path, record)  # 等锁的时候别人可能已经写好
        if stored is not None and stored.basis == record.basis:
            return stored
        if stored is not None:
            _keep_superseded(path, stored)
        _evict_oldest("dec_*.json", MAX_RECORDS)
        atomic_write(path, record.model_dump_json(indent=2))
    return record


def _same_decision(path: Path, record: DecisionRecord) -> DecisionRecord | None:
    """这个编号下已落库的那一份；没有或损坏时返回 None，由这次算出的补上。"""
    try:
        stored = DecisionRecord.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except DAMAGED:
        _log.warning("记录 %s 损坏，用重算的结果替换", path.name)
        return None
    # 编号只含摘要前缀，返回前核对全量：绝不把别的参数算出的结果当成这次的
    if _identity(stored) != _identity(record):
        raise DecisionIdCollision(f"编号 {record.decision_id} 已被另一组输入或参数占用")
    return stored


def _keep_superseded(path: Path, stored: DecisionRecord) -> None:
    """旧依据算出的记录原样另存一份。原文件等新记录写好才被替换：写不进去时，旧的还打得开。"""
    _evict_oldest("superseded_*.json", MAX_DERIVED)
    atomic_write(path.with_name(f"superseded_{stored.decision_id}_{stored.basis}.json"),
                 path.read_text(encoding="utf-8"))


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
    try:
        text = _path(decision_id).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return DecisionRecord.model_validate_json(text)


def count() -> int:
    return sum(1 for _ in RUNS.glob("dec_*.json"))


def _index_row(path: Path) -> dict | None:
    """索引只需要每份记录的几个字段；记录不可变，按修改时间记住上次读到的结果。坏文件跳过。"""
    stamp = _mtime(path)
    known = _index_rows.get(path)
    if known and known[0] == stamp:
        return known[1]
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        row = {
            "decision_id": d["decision_id"], "asof": d["asof"],
            "scenario_id": d["scenario_id"], "created_at": d["created_at"],
            "engine_version": d.get("engine_version", ""),
            "conclusion": d["conclusion"],
            "class_weights": d["class_weights"],
            "guardrails_triggered": sum(
                1 for a in d["guardrail_actions"] if a["triggered"] and a["rule"] != "projection"),
        }
    except (OSError, *DAMAGED):
        return None
    _index_rows[path] = (stamp, row)
    return row


def list_index() -> list[dict]:
    """落库记录的清单，照存的样子列；引擎版本不是现在的，打开时会按新口径重算。"""
    paths = sorted(RUNS.glob("dec_*.json"))
    for gone in set(_index_rows) - set(paths):
        _index_rows.pop(gone, None)
    rows = [row for path in paths if (row := _index_row(path)) is not None]
    return sorted(rows, key=lambda x: str(x["created_at"]), reverse=True)


def derived(name: str, compute: Callable[[], dict], lane: Lane = SHARED) -> dict:
    """派生结果（回测、日更、利差台）：有缓存直接返回，否则排队算一次并落盘。

    排到之后先看结果是否已经由别人算好。磁盘写不进去时照常返回刚算出的结果。
    """
    cached = read_json(name)
    if cached is not None:
        return cached
    with lane.turn():
        cached = read_json(name)
        if cached is None:
            cached = compute()
            try:
                write_json(name, cached)
            except OSError as exc:
                _log.warning("派生结果 %s 写不进磁盘，下次重算：%s", name, exc)
        return cached


def read_json(name: str) -> dict | None:
    """读一份派生文件；没有、读不了、是空的或不是一个 JSON 对象都当作没有，由调用方重算。"""
    path = RUNS / f"{name}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, *DAMAGED):
        return None
    with suppress(OSError):
        os.utime(path)  # 记下最近一次使用：淘汰时先清没人再看的；只读的卷记不了也不要紧
    return payload if isinstance(payload, dict) and payload else None


def write_json(name: str, payload: dict) -> None:
    """写一份派生文件；同一类（名字第一段相同）超过上限时淘汰最久没用的。"""
    _evict_oldest(f"{name.split('_')[0]}_*.json", MAX_DERIVED)
    atomic_write(RUNS / f"{name}.json", json.dumps(payload, ensure_ascii=False))

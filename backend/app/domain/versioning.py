"""代码版本标识（写入血缘字段 code_version）与派生结果的缓存键。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENGINE_VERSION = "v1.3.0"  # 引擎数值口径变化时递增；进入回测、日更等派生结果的缓存键


@lru_cache(maxsize=1)
def code_version() -> str:
    # 容器构建上下文不复制 .git；由受校验的 OCI build arg 保留真实提交血缘。
    revision = os.getenv("APP_REVISION", "").strip()
    if re.fullmatch(r"[0-9a-fA-F]{7,40}", revision):
        return f"git:{revision[:7].lower()}"
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
        return f"git:{sha}"
    except Exception:
        return f"engine:{ENGINE_VERSION}"


def result_cache_key(kind: str, payload: dict) -> str:
    """派生结果缓存键：配置、数据内容、引擎版本任一变化都会换键，不会读到旧结果。"""
    from .market_data import dataset_digest
    identity = {"engine": ENGINE_VERSION, "data": dataset_digest(), "payload": payload}
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return f"{kind}_{digest[:16]}"

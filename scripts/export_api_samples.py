"""重新导出 docs/api_samples/：前端和对接方照着写代码的接口样例。

在临时目录里从空存储开始，按固定顺序调用真实接口，写出每个接口的原始响应。
每次都会变的三个字段（运行耗时、创建时间、代码版本）换成固定值，
所以口径不变时重复导出不产生差异；口径变了，差异就是这次改动对外的影响。

用法（仓库根目录）：
    uv run --project backend python scripts/export_api_samples.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "docs" / "api_samples"
sys.path.insert(0, str(ROOT / "backend"))

VOLATILE = {"engine_runtime_ms": 0.0, "created_at": "2026-07-12T00:00:00+00:00",
            "code_version": "git:sample"}


def _freeze(value):
    if isinstance(value, dict):
        return {k: VOLATILE.get(k, _freeze(v)) for k, v in value.items()}
    return [_freeze(v) for v in value] if isinstance(value, list) else value


def collect() -> dict[str, object]:
    """{样例名: 响应}。存储改到临时目录，不读也不写本机 data/runs。"""
    from fastapi.testclient import TestClient

    from app import main
    from app.services import outcomes, store

    original = store.RUNS, outcomes.OUTCOMES_PATH
    with tempfile.TemporaryDirectory() as tmp:
        store.RUNS, outcomes.OUTCOMES_PATH = Path(tmp), Path(tmp) / "outcomes.json"
        try:
            client = TestClient(main.app)

            def call(method: str, path: str, **kwargs):
                response = client.request(method, path, **kwargs)
                response.raise_for_status()
                return _freeze(response.json())

            return {
                "meta": call("GET", "/api/meta"),
                "config_defaults": call("GET", "/api/config/defaults"),
                "decision_bundle": call("POST", "/api/decisions/run",
                                        json={"scenario_id": "recovery_2026"}),
                "overview": call("GET", "/api/overview"),
                "cockpit": call("GET", "/api/cockpit"),
                "daily": call("GET", "/api/daily"),
                "weekly": call("GET", "/api/weekly-report"),
                "spread_desk": call("GET", "/api/spread-desk"),
                "compare": call("GET", "/api/scenarios/compare"),
                "backtest": call("POST", "/api/backtest/run", json={}),
                "outcomes": call("GET", "/api/outcomes?backfill=true"),
                "decisions_index": call("GET", "/api/decisions"),
            }
        finally:
            store.RUNS, outcomes.OUTCOMES_PATH = original


def main() -> None:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    for name, payload in collect().items():
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        (SAMPLES / f"{name}.json").write_text(text + "\n", encoding="utf-8")
        print(f"{name}.json  {len(text.encode()):>7} B")


if __name__ == "__main__":
    main()

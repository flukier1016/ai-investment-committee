"""接口样例防线：docs/api_samples 必须跟得上真实接口。

防止样例长期过期：7 月起周报和账本多了立场字段，样例却停在旧形状，照着样例
写代码的人会写错。字段和文字逐一比较；数字按容差比较，因为样例在 macOS 上
导出、CI 在 Linux 上跑，末位可以不同。
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")


@pytest.fixture(scope="module")
def current() -> dict:
    spec = importlib.util.spec_from_file_location(
        "export_api_samples", ROOT / "scripts" / "export_api_samples.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.collect()


def _differences(sample, live, path="$") -> list[str]:
    if isinstance(sample, dict) and isinstance(live, dict):
        if sample.keys() != live.keys():
            return [f"{path} 字段不同：{sorted(sample.keys() ^ live.keys())}"]
        return [d for k in sample for d in _differences(sample[k], live[k], f"{path}.{k}")]
    if isinstance(sample, list) and isinstance(live, list):
        if len(sample) != len(live):
            return [f"{path} 长度 {len(sample)} → {len(live)}"]
        return [d for i, pair in enumerate(zip(sample, live, strict=True))
                for d in _differences(*pair, f"{path}[{i}]")]
    if isinstance(sample, float | int) and isinstance(live, float | int) \
            and not isinstance(sample, bool) and not isinstance(live, bool):
        close = live == pytest.approx(sample, rel=2e-3, abs=5e-5)
        return [] if close else [f"{path} 数值 {sample} → {live}"]
    if isinstance(sample, str) and isinstance(live, str):
        same = NUMBER.sub("#", sample) == NUMBER.sub("#", live)
        return [] if same else [f"{path} 文字 {sample[:60]!r} → {live[:60]!r}"]
    return [] if sample == live else [f"{path} {sample!r} → {live!r}"]


def test_samples_match_the_current_api(current):
    assert {p.stem for p in (ROOT / "docs" / "api_samples").glob("*.json")} == set(current)
    stale = []
    for name, live in current.items():
        sample = json.loads((ROOT / "docs" / "api_samples" / f"{name}.json")
                            .read_text(encoding="utf-8"))
        stale += [f"{name}{d[1:]}" for d in _differences(sample, json.loads(json.dumps(live)))]
    assert not stale, "样例过期，请运行 scripts/export_api_samples.py：\n" + "\n".join(stale[:12])


def test_comparison_actually_notices_changes(current):
    """对照：少一个字段、改一个数、改一句话都必须被发现。"""
    live = json.loads(json.dumps(current["spread_desk"]))
    for change in (lambda d: d["constraints"].pop("isolation"),
                   lambda d: d["overlay_ledger"].update(gross_exposure=0.9),
                   lambda d: d["thresholds"].update(rule="不同的规则")):
        altered = json.loads(json.dumps(live))
        change(altered)
        assert _differences(live, altered)

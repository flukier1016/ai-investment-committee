<div align="center">

# AI Investment Committee

**A reproducible asset-allocation demo with traceable signals, views and portfolio weights.**

[Method](#method) · [Quick start](#quick-start) · [Data and safety](#data-and-safety) · [简体中文](README.zh-CN.md)

[![CI](https://github.com/flukier1016/ai-investment-committee/actions/workflows/ci.yml/badge.svg)](https://github.com/flukier1016/ai-investment-committee/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-1E2761?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-0F766E?style=flat-square)
</div>

This project implements a three-layer investment committee workflow: a Risk Parity strategic prior, tactical views from momentum, the investment clock and equity risk premium, and Black–Litterman fusion followed by risk constraints. The result can be inspected from inputs and signals through views to final allocations.

**Every figure is computed from fixed-seed synthetic data.** This is a research and engineering demonstration, not a live investment service or investment advice. The UI supports Chinese and English; the existing default is Chinese and can be switched in the interface.

<p align="center"><img src="docs/images/trace.en.jpg" alt="Decision trace dashboard" width="100%"></p>

## Method

| Layer | Method | Role |
| --- | --- | --- |
| Strategic | Risk Parity | Establishes the strategic prior, risk budgets and within-bucket allocation. |
| Tactical | Time Series Momentum | Produces trend-based views that can abstain when inputs are unsuitable. |
| Tactical | Merrill Lynch Investment Clock | Forms macro views from point-in-time growth and inflation states. |
| Tactical | Equity Risk Premium | Forms relative-value views from equity/bond risk-premium signals. |
| Fusion | Black–Litterman Model | Combines prior and standardized views before deterministic risk projection. |

The trace displays **L1 signals**, **L2 view assembly and fusion**, and **L3 projected weights and attribution**. The allocation is represented as 27 assets, seven buckets and five asset classes. The same data, as-of date, scenario, configuration and engine version always give the same decision ID and weights. Contributions and guardrail adjustments reconcile to each bucket target. See [architecture](docs/architecture.md) for the detailed construction rules (Chinese).

## What is included

- A nine-module React interface: overview, configuration, trace, portfolio cockpit, scenarios, backtest, daily cockpit, weekly report and spread desk.
- Decision reports, lineage, view attribution and a decision-outcome ledger.
- Monthly walk-forward backtests and benchmarks using the included synthetic data and documented cost assumptions.
- A command-line interface, FastAPI service and container deployment.
- Experimental model-client code that is **off by default and not connected to the decision pipeline**. The deterministic engine computes the weights.

<table><tr><td width="50%"><img src="docs/images/cockpit.en.jpg" alt="Portfolio cockpit"></td><td width="50%"><img src="docs/images/backtest.en.jpg" alt="Backtest dashboard"></td></tr></table>

## Quick start

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/), Git and Node.js 22.12+ (or Node.js 20.19+). Docker is optional.

```bash
git clone https://github.com/flukier1016/ai-investment-committee.git
cd ai-investment-committee
make install
make dev
```

Open the Vite address printed in the terminal, normally `http://localhost:5173/`. The API is at `http://127.0.0.1:8000`, with a health check at `/api/health` and development API docs at `/docs`. Stop both processes with `Ctrl-C`.

For a single local port, build the UI and serve it through FastAPI:

```bash
make build
make backend
```

Then open `http://127.0.0.1:8000/`. Alternatively, with Docker Compose:

```bash
APP_REVISION="$(git rev-parse HEAD)" docker compose up --build -d --wait --wait-timeout 300
curl http://127.0.0.1:8000/api/health
docker compose down
```

The Compose named volume holds local decision records and is retained by `docker compose down`.

## Data and safety

- The market, macro and risk-premium inputs in `data/demo/` are synthetic, and CI checks that they reproduce byte for byte. Scenarios are hand-written dates and notes. `data/runs/` is ignored local runtime state.
- `data/demo/legacy/` keeps display material from an earlier static page, including news headlines marked as compiled from public sources and a market snapshot with no recorded origin. None of it enters a calculation, and the interface only uses its event calendar and questionnaire.
- The development API has no authentication. Use it locally or in a controlled environment, and review deployment controls before exposing it.
- Built-in limits for a public demo: 60 computations per client every 10 minutes and 600 per hour site-wide (HTTP 429). A decision or a quarterly backtest counts as 1, a monthly backtest as 3 and a weekly one as 10; malformed requests, out-of-range dates and results that are already stored are free, infeasible limits are not. Reopening an unsaved decision by its id has a separate allowance, five times as large. Request bodies are capped at 64 KB (413) and must arrive within 10 seconds (408). Three separate queues keep custom backtests and reopened decisions from blocking the shared pages (503 when a queue is full). Stored decisions (1,000), outcome entries (300) and cached results (100 of each kind) are capped too. Adjust the counts with `AIC_POST_LIMIT_PER_CLIENT`, `AIC_POST_LIMIT_PER_HOUR`, `AIC_MAX_DECISION_RECORDS`, `AIC_MAX_OUTCOME_ENTRIES` and `AIC_MAX_DERIVED_RESULTS`.
- Clients are told apart by the `X-Real-IP` header that the hosting platform writes. If your platform uses another header, set `AIC_CLIENT_IP_HEADER`. Without a proxy in front, callers can forge it and only the site-wide limit holds.
- Optional tactical input failures result in explicit abstention; core data failures stop the calculation. Backtests use point-in-time rules but remain demonstrations on synthetic data.
- The default workflow does not call an LLM or require API credentials. Setting a model API key alone does not enable the experimental client.
- Turnover in the risk explanation is a theoretical proxy relative to the strategic prior, not executed trading volume.

## Tests and development

```bash
make test      # backend acceptance tests
make build     # TypeScript check and frontend build
cd frontend && npx playwright install chromium && cd ..
make e2e       # browser interaction tests
```

Playwright may reuse services on ports 8000 and 5173; check that they belong to this project before running it. Other commands include `make data`, `make backend` and `make frontend`. See [architecture](docs/architecture.md), [handoff](docs/HANDOFF.md) and [change history](docs/CHANGELOG.md) for implementation rules, data contracts and tests. These detailed references are currently in Chinese.

## License

[MIT](LICENSE). Contributions and issue reports are welcome.

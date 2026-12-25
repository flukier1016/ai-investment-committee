# Frontend

React 19 + TypeScript + Vite + ECharts. The pages only render what the API returns; every number is computed by the Python engine in `../backend`. How to install and run the whole project is in the [main README](../README.md).

```bash
npm install
npm run dev      # http://localhost:5173, proxies /api to the backend on port 8000
npm run lint     # Oxlint
npm run build    # type check (sources and browser tests) and production build
npx playwright test  # starts the backend and the dev server if they are not running
```

| Path | What it holds |
| --- | --- |
| `src/pages/` | The nine modules; `TracePage.tsx` is the main one. |
| `src/useLoad.ts`, `src/components/LoadError.tsx` | Loading data and showing errors with a retry button. Use these two on every page. |
| `src/config.ts` | Saved settings and the range of every field, checked against the backend schema by `tests/backend/test_api.py`. |
| `src/i18n/` | English entries keyed by the Chinese text. `dict-data.ts` covers fixed texts returned by the API. |
| `src/meta.ts`, `src/styles/` | Colors for both themes. Charts read them from `chartTheme()`; do not write hex values in pages. |
| `e2e/` | Browser tests: interaction, layout at four widths, contrast, chart pixels and wording in both languages. |
| `scripts/capture_screenshots.mjs` | Retakes the README images. |

The rules that changes must keep are in the [handoff document](../docs/HANDOFF.md) (in Chinese).

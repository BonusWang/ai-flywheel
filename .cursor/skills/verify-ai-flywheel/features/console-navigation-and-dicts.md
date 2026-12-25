# Console navigation and dicts

Console navigation and dicts ensures the unified dictionary catalog, the `/api/site/about` MCP catalog, and all four console SPA routes serve cleanly without stale labels or retired endpoints.

## Sub-features

- `dicts-catalog-complete` serves all 9 dictionary categories (`>= 57` builtin items) including `rule_status.parked` and `client_type.antigravity`.
- `about-mcp-catalog` serves `/api/site/about` with all 7 MCP tools and real pipeline overview metrics.
- `spa-routes-served` serves HTTP `200` HTML for `/`, `/runs`, `/rules`, and `/settings`; legacy `/automations` and `/about` are client-side redirects to `/settings?tab=schedule` and `/`.

## How to get to it (user POV)

- Open `/`, `/runs`, `/rules`, or `/settings` in a browser.
- Call `GET /api/site/dicts` and `GET /api/site/about`.

## Driving it with verify_harness.py

Preconditions:

- Frontend bundle has been built (`cd frontend && npm run build`) so `frontend/dist/index.html` exists.
- Isolated instance is running and `verify_harness.py doctor --state <state>` exits `0`.

- **Run navigation and dicts journey.** Run `.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py drive --state <state> --feature console-navigation-and-dicts`. Exit code is `0` and stdout JSON reports `"ok": true`.
- **Confirm dictionary and MCP catalog.** Inspect `<evidence_dir>/console-navigation-and-dicts/proof.json`: `dicts_catalog` records HTTP `200` with `total >= 57`; `about_payload` records HTTP `200` with `mcp_tools == 7`; `spa_all_4_routes_200` confirms all 4 routes return HTML.
- **Browser check (optional visual pass).** Open `<url>/runs` and confirm top status pills and row badges show identical labels from `/api/site/dicts`; open `<url>/rules` and confirm initial mount fires only 3 GET requests (`rules/audit`, `growth-metrics`, `rules`) instead of loading inactive tabs.

## Gotchas

- If `frontend/dist/` has not been built in this checkout, SPA routes return `404` even though `/health` and `/api/site/*` work.
- `/api/v1/overview` and `/api/site/settings` are retired and must return `404`.

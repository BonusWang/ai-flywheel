# Policy YAML editor

Policy YAML editor lets a user inspect effective policies, validate and preview YAML edits server-side without writing disk, persist sparse LF-only overrides under `data/policies/`, and reset back to base layers.

## Sub-features

- `policy-list` returns effective YAML and override metadata for all loaded policies.
- `policy-preview-valid` validates valid YAML (including block scalars) and renders live injected text with zero disk or DB writes.
- `policy-preview-reject-dup` refuses duplicate YAML mapping keys via strict server-side parsing.
- `policy-save-readback` persists a sparse LF-only file at `<base_dir>/data/policies/<policy_id>.yaml` and confirms it through a second `GET /api/site/policies`.
- `policy-reset` removes the local override file via `DELETE /api/site/policies/<policy_id>`.

## How to get to it (user POV)

- Open `/rules` in the browser and select the `执行规矩` tab.
- Call `GET /api/site/policies`, `POST /api/site/policies/{policy_id}/preview`, `PUT /api/site/policies/{policy_id}`, and `DELETE /api/site/policies/{policy_id}`.

## Driving it with verify_harness.py

Preconditions:

- Isolated instance is running and `verify_harness.py doctor --state <state>` exits `0`.
- `<base_dir>/data/policies/anti_laziness.yaml` does not exist prior to the run.

- **Run full policy YAML journey.** Run `.venv\Scripts\python.exe .cursor/skills/verify-ai-flywheel/scripts/verify_harness.py drive --state <state> --feature policy-yaml-editor`. Exit code is `0` and stdout JSON reports `"ok": true`.
- **Confirm read-only preview.** Inspect `<evidence_dir>/policy-yaml-editor/proof.json`: step `preview_valid_readonly` records HTTP `200`, `"ok": true`, and `"disk_absent": true`; step `preview_duplicate_key_rejected` records HTTP `200` with `"ok": false`.
- **Confirm atomic LF persistence and reset.** Inspect `save_and_readback` (`"status": 200`, `"lf_only": true`) and `delete_reset_cleanup` (`"status": 200`, `"file_removed": true`).
- **Browser check (optional visual pass).** Open `<url>/rules`, click tab `执行规矩`, edit a rule line without clicking `保存`, verify network `POST /api/site/policies/anti_laziness/preview` returns `200` and updates `注入文本预览`, then click `放弃修改`.

## Gotchas

- `PUT /api/site/policies/{policy_id}` only accepts `{"raw_yaml": "..."}`; legacy JSON-patch payloads and `/yaml` or `/reset` routes are retired.
- On narrow viewports, the floating `回到顶部` button can sit near `复制预览文本`; verify the preview pane content directly or widen the viewport before clicking copy.
- `preview` returns HTTP `200` with `{"ok": false, "issues": [...]}` for YAML validation issues rather than HTTP `422`, so live editor debouncing does not flood browser console errors.

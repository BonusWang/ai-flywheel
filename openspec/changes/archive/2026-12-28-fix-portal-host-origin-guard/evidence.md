# Evidence: fix-portal-host-origin-guard

## 门禁（最终树，2026-12-28）

- `python scripts/verify_repo.py`（退出码 0，原样输出见工作树内 gitignored 证据目录的 `verify_repo.log`）：
  - `[PASS] guardrails: 132 positive control(s) / root guard(s) held`（repo-hygiene 24/24、arch-structure 25/25、wiki-validator 52/52、wiki-postflight 6/6、wiki-checker 16/16、root-guard 9/9）
  - `[PASS] hygiene: 721 file(s) clean`（scanned 721，hits 0）
  - `[PASS] openspec`（scanned 21，hits 0）
  - `[PASS] pytest: 1926 passed in 467.54s (0:07:47)`
  - `OK: 4 check(s) passed.`
- `openspec validate --all --strict`（退出码 0）：`Totals: 21 passed, 0 failed (21 items)`。
- 定向：`pytest tests/test_portal_host_origin_guard.py -q` → 28 passed；`pytest tests/test_supervisor_service_identity.py tests/test_arch_invariants.py tests/test_config_explain_and_cleanup.py tests/test_portal_host_origin_guard.py -q` → 213 passed。

## 真实运行（临时实例，独立端口与临时数据目录，不使用 8765 端口、不改主工作区数据）

- 修复前（`origin/main` `312f420`）与修复后（本分支）同组 HTTP 探针，状态码/响应头/mtime 原样记录在 gitignored 证据目录的 `baseline_probe.json`、`after_probe.json`、`after_extra.json`；摘要见 `design.md` 与 PR 行为矩阵。
- 修复前：恶意 `Origin` 预检 200 + `access-control-allow-origin: *`；恶意 `Origin` GET 200 + `*`；恶意 `Origin` 无体 POST `/api/site/core-card/refresh` 200 且 `FLYWHEEL-CORE.md` mtime 变化；`Host: evil.example` 200。
- 修复后：恶意 `Origin` 预检 400 `Disallowed CORS origin` 无 CORS 头；恶意 `Origin` GET 403 `Disallowed Origin` 无 CORS 头；恶意 `Origin` 无体 POST 403 且 mtime 未变（无 `Origin` 对照 200 且 mtime 变化）；`Host: evil.example` 400 `Invalid host header`；正常回环 Host（`127.0.0.1`、`localhost`、`[::1]`）与 `/mcp` 行为符合预期。
- IPv6 实际监听 `--host ::1`：`[::1]` 与 `localhost` Host 200，非回环 Host 400，恶意 Origin 403。
- 非回环 `--host 0.0.0.0` 未配置 `server.allowed_hosts`：启动日志含告警消息行（指明 `server.allowed_hosts`），回环 Host 200，非回环 Host 400。
- Vite 开发代理探针：改 `changeOrigin: false` 前转发后 `Host: 127.0.0.1:<target-port>` 与 `Origin: http://localhost:<vite-port>` 不同源；改后两者同为 `localhost:<vite-port>`。
- 临时 serve 进程已停止，临时数据目录与探针目录已清理。

## 未核实

- 未用真实浏览器驱动控制台页面（仅探针覆盖同源 `/` 与 API）；Windows 之外平台的实际运行未验证。

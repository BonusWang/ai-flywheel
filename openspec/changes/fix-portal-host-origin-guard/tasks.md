## 1. 实现门户 Host / Origin 边界

- [x] 1.1 新增 `backend/ai_flywheel/core/portal_security.py`：默认回环主机、Host 允许集合、Origin 解析/规范化/同源比较、`_OriginGuard`、`PortalRequestGuardMiddleware`（内部 `TrustedHostMiddleware(www_redirect=False)`，`/mcp` 透传）、`PortalCORSMiddleware` 与共享配置的 `allowed_mcp_hosts` / `allowed_mcp_origins`、`is_loopback_bind_host`。 【static】
- [x] 1.2 在 `backend/ai_flywheel/app.py` 装配：最外层 `PortalRequestGuardMiddleware`、路径作用域 `PortalCORSMiddleware`；MCP `TransportSecuritySettings` 改用共享配置（移除 `testserver`）；lifespan 在非回环绑定且 `server.allowed_hosts` 为空时打 `ai_flywheel.security` WARNING。 【static】
- [x] 1.3 `backend/ai_flywheel/config.py` 增加 `ServerConfig.allowed_hosts` / `allowed_origins` 默认空列表与 `EXPLAINED_KEYS` 两项；`backend/ai_flywheel/runtime.py` 将两项加入 `STARTUP_ONLY_PATHS`；`backend/ai_flywheel/cli.py` 把解析后的绑定主机传给 `create_app(bind_host=...)`。 【static】

## 2. 合法调用方与开发模式

- [x] 2.1 `frontend/vite.config.ts` 四个代理条目改为 `{ target: 'http://127.0.0.1:8765', changeOrigin: false }`，保留浏览器 Host；经程序化 Vite 代理实测后端收到 `Host` 与 `Origin` 同源（改前为 `Host: 127.0.0.1:18765` + `Origin: http://localhost:15173`，改后均为 `localhost:15173`）。 【real】
- [x] 2.2 `tests/conftest.py` 将 `TestClient` 默认 `base_url` 指向 `http://127.0.0.1:8765`；`tests/test_supervisor_service_identity.py` 两处依赖旧通配预检/无 Host scope 的断言与辅助按新契约更新。 【test】

## 3. 测试

- [x] 3.1 新增 `tests/test_portal_host_origin_guard.py`：Host 正反样本、配置主机、Origin 无/同源/配置/外部/`null`/跨端口/畸形、预检 400 无 CORS 头、实际 403 无 CORS 头、无体 POST 无副作用与阳性对照、Host 先于 Origin、Vite 代理配置、MCP 行为不变与共享配置、非回环告警及不告警分支。 `pytest tests/test_portal_host_origin_guard.py -q` 预期 28 passed。 【test】
- [x] 3.2 相关测试组合（新测试 + 主管身份 + 架构不变量 + 配置解释）全绿：`pytest tests/test_supervisor_service_identity.py tests/test_arch_invariants.py tests/test_config_explain_and_cleanup.py tests/test_portal_host_origin_guard.py -q`（213 passed）。 【test】
- [x] 3.3 全量 `pytest tests -q` 全绿（含 `tests/plugins`）：`verify_repo.py` 的 pytest 步骤 1926 passed（含 `tests/plugins`）。 【test】

## 4. 文档同步

- [x] 4.1 `flywheel.yaml.example` 增加 `server.allowed_hosts: []` 与 `server.allowed_origins: []` 及注释。 【static】
- [x] 4.2 `README.md` 配置参考补充两项配置与 Host/Origin 边界说明（400/403/预检 400、默认不放行回环其他端口、Vite `changeOrigin: false`、非回环监听 WARNING 指 `server.allowed_hosts`）。 【static】
- [x] 4.3 `docs/SECURITY.md` 更新可信边界、非回环监听与残余风险，替换「无 Host/Origin 校验、CORS 通配」的旧描述。 【static】

## 5. 真机验证（临时实例，不使用 8765 端口，不改主工作区数据）

- [x] 5.1 基线（修复前 `origin/main` 代码）临时 `flywheel serve` 真实 HTTP 探测第 5/6/7/8 条放行：预检 `Origin: https://evil.example` 200 + `ACAO: *`；实际 GET 200 + `ACAO: *`；无体 POST `/api/site/core-card/refresh` 200 且核心卡 mtime 变化；`Host: evil.example` 200。 【real】
- [x] 5.2 修复后临时 `flywheel serve` 真实 HTTP 探测第 1–10 条：正常 Host `/health`、`/`、`/api/site/knowledge?limit=1` 无 Origin 与同源 Origin 均 200；恶意 Origin 预检 400 无 `ACAO`；恶意 Origin 实际 GET 403 无 `ACAO`；恶意 Origin 无体 POST `/api/site/core-card/refresh` 403 且核心卡文件 mtime 未变（无 Origin 对照 200 且变化）；`Host: evil.example` 400；`Host: localhost:<port>` 200；`Host: [::1]:<port>` 200；`/mcp` initialize 正常 200 且恶意 Host 仍 421。 【real】
- [x] 5.3 修复后 `flywheel serve --host ::1` 实际 IPv6 回环监听：`Host: [::1]:<port>` 与 `Host: localhost:<port>` 返回 200，恶意 Host 400、恶意 Origin 403；`flywheel serve --host 0.0.0.0`：启动日志含指向 `server.allowed_hosts` 的 WARNING 行，回环 Host 200，非回环 Host 400。 【real】
- [x] 5.4 停止临时 serve 进程并清理临时数据目录与探针目录。 【real】

## 6. 门禁与提交

- [x] 6.1 最终树上运行 `python scripts/verify_repo.py` 与 `openspec validate --all --strict`，命令、通过数、扫描计数原样记录到工作树内不入库的证据文件（`data/portal-origin-guard-evidence/`）。 【test】
- [x] 6.2 卫生检查：改动文件与提交信息无本机绝对路径、用户名、个人昵称、公司/业务名、凭据；`frontend/tsconfig.tsbuildinfo` 等构建产物不入暂存；提交并推送分支，开 draft PR（含调查表、设计摘要、行为矩阵、待拍板判断点、证据等级）。 【static】
- [x] 6.3 PR 读回核对，验证完成后转 ready；归档、合入、重启线上服务留给维护者。 【static】

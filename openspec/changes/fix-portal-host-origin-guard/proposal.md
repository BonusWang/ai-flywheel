## Why

1. **现象（修复前实测）**：默认监听 `127.0.0.1:8765` 的门户应用没有 Host 校验，且全局 `CORSMiddleware` 为 `allow_origins=["*"]` / `allow_methods=["*"]` / `allow_headers=["*"]`。临时实例上实测：`OPTIONS /api/site/runs` 带 `Origin: https://evil.example` 返回 200 与 `access-control-allow-origin: *`；`GET /api/site/knowledge?limit=1` 带同一 Origin 返回 200 与 `access-control-allow-origin: *`；无请求体的 `POST /api/site/core-card/refresh` 带同一 Origin 返回 200 且核心索引卡文件修改时间发生变化；`GET /health` 带 `Host: evil.example` 返回 200。只有 `/mcp` 子应用启用了 DNS 重绑定保护与允许的 host/origin 列表（`app.py` 的 `TransportSecuritySettings`，挂载于 `/mcp`）。
2. **影响**：维护者浏览器里的任意恶意页面可以读取本机门户 API 的响应（知识列表含知识根路径与文档元数据），也可以借不带请求体的接口（`POST /api/site/seed`、`/api/site/automations/recover`、`/api/site/core-card/refresh`、`/api/site/queue/sync`、`/api/site/dream/run`）触发状态变化；DNS 重绑定还能让恶意域名指向回环端口后绕过浏览器同源策略。带请求体的写接口因要求 JSON 返回 422，但简单 `POST` 绕不过。
3. **根因**：门户入口缺少 Host 与 Origin 的请求边界校验，CORS 配置为通配而非白名单；默认信任边界「谁能在本机访问回环端口」在浏览器侧被跨源请求与 DNS 重绑定穿透。
4. **目标**：默认配置下（不放宽任何配置）门户只放行回环 Host 与同源/显式配置的 Origin；合法调用方（同源 Web 控制台、CLI、客户端 Hook、MCP、仓内脚本与测试）不受影响；`/mcp` 子应用行为不变；新增配置项有安全默认值并同步文档。

## What Changes

- **门户请求边界中间件**（`backend/ai_flywheel/core/portal_security.py` + `app.py` 装配）：
  - 最外层先校验 `Host`：默认只放行 `127.0.0.1`、`localhost`、`[::1]`（任意端口，大小写不敏感），可用 `server.allowed_hosts` 追加主机名；其他、缺失或格式非法的 `Host` 返回 400，请求不进任何路由；
  - 再校验 `Origin`：无 `Origin` 的请求（CLI、Hook、本机脚本、测试）放行；`Origin` 与请求同源（协议、主机、端口一致，默认端口归一化、主机大小写不敏感）放行；`Origin` 在 `server.allowed_origins` 中放行；其余来源（含 `null`、格式非法、默认不回环跨端口）实际请求返回 403，预检返回 400 且不带 `access-control-allow-origin`，均不进入路由、不产生状态变化；
  - 门户 `CORSMiddleware` 改为只对 `server.allowed_origins` 中的来源回显允许头，不再通配；`/mcp` 保留既有通配 CORS 与其自身的 DNS 重绑定保护，跳过门户边界校验。
- **配置项**（`backend/ai_flywheel/config.py` `ServerConfig`）：新增 `server.allowed_hosts: list[str] = []` 与 `server.allowed_origins: list[str] = []`；同一份配置同时喂给 MCP 子应用的 `TransportSecuritySettings` 允许列表，不造两套口径；两项列为启动期设置（修改后重启生效）并进入 `flywheel config explain`。
- **MCP 子应用**：允许 host/origin 列表从共享配置生成，默认回环集合与 origin 集合保持不变；移除原硬编码中的测试专用主机名 `testserver`（所有测试的 `TestClient` 改为默认回环 `base_url`，生产默认白名单不含测试主机名）。
- **非回环监听**：`flywheel serve --host` 绑到非回环地址且 `server.allowed_hosts` 为空时，Host 校验照常生效（非回环 `Host` 返回 400），并在启动日志打印一条 WARNING 指明 `server.allowed_hosts`。
- **前端开发模式**：`frontend/vite.config.ts` 的四个代理条目改为对象形式并设置 `changeOrigin: false`，保留浏览器 `Host`，使经 Vite 代理到后端的请求 `Host` 与 `Origin` 同源（原先字符串简写会改写 `Host` 为目标地址，导致跨源判断失败）。
- **文档与测试**：`README.md` 配置参考、`flywheel.yaml.example`、`docs/SECURITY.md` 同步更新；新增 `tests/test_portal_host_origin_guard.py` 覆盖 Host/Origin/预检/无体 POST 无副作用/MCP 不变/非回环告警/开发代理配置；`tests/conftest.py` 让 `TestClient` 默认使用回环 `base_url`；更新主管身份测试中依赖旧通配预检行为的两处断言。

## Capabilities

### New Capabilities

- `portal-request-boundary`: 门户 HTTP 入口的 Host 与 Origin 校验、CORS 白名单、非回环监听告警与共享配置契约。

## Impact

- 后端：`backend/ai_flywheel/core/portal_security.py`（新增）、`backend/ai_flywheel/app.py`、`backend/ai_flywheel/config.py`、`backend/ai_flywheel/cli.py`、`backend/ai_flywheel/runtime.py`
- 前端：`frontend/vite.config.ts`（仅开发代理配置；构建产物不变）
- 配置与文档：`flywheel.yaml.example`、`README.md`、`docs/SECURITY.md`
- 测试：`tests/test_portal_host_origin_guard.py`（新增）、`tests/conftest.py`、`tests/test_supervisor_service_identity.py`
- 规范：`openspec/changes/fix-portal-host-origin-guard/specs/portal-request-boundary/spec.md`（新增能力基线）
- 不新增第三方依赖、HTTP 路由、MCP 工具、SQLite 结构或前端页面行为；`/mcp` 子应用的安全设置保持等价（仅移除测试专用主机名 `testserver`）。

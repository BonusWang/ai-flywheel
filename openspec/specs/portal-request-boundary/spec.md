# portal-request-boundary Specification

## Purpose
TBD - created by archiving change fix-portal-host-origin-guard. Update Purpose after archive.
## Requirements
### Requirement: 门户请求在进入路由前校验 Host

门户应用（`/mcp` 子应用路径除外）MUST 对每个 HTTP 请求在进入任何路由、凭据检查或 CORS 处理之前校验 `Host` 头。默认允许主机名为 `127.0.0.1`、`localhost`、`[::1]`，任意端口，主机名大小写不敏感；`server.allowed_hosts` 配置的主机名 MUST 追加到允许集合（任意端口，IPv6 字面量按规范方括号形式匹配）。其他 `Host`、缺失 `Host` 或格式非法的 `Host` MUST 返回 400，且请求 MUST NOT 到达任何路由或产生状态变化。

#### Scenario: 回环 Host 的三种写法带任意端口

- **WHEN** 客户端分别以 `Host: 127.0.0.1:8765`、`Host: localhost:8765`、`Host: [::1]:8765` 或 `Host: localhost` 请求 `/health` 与 `/api/site/knowledge?limit=1`
- **THEN** 响应状态码为 200，路由正常处理。

#### Scenario: 非回环 Host 被拒绝且路由不可达

- **WHEN** 客户端以 `Host: evil.example`、`Host: evil.example:8765` 或 `Host: 127.0.0.1.evil.example` 请求 `/health`、`/`、`/api/site/knowledge?limit=1` 或 `POST /api/site/seed`
- **THEN** 每个响应状态码为 400 且正文为 `Invalid host header`，`/api/site/seed` 不产生任何规则或数据。

#### Scenario: 配置的允许主机名追加到默认集合

- **WHEN** `server.allowed_hosts` 配置为 `["My-Host.Local", "fd00::1"]`，客户端以 `Host: my-host.local:9000` 或 `Host: [fd00::1]:9000` 请求，或以 `Host: other.example:9000` 请求
- **THEN** 配置的主机名返回 200 且默认同源规则仍适用；未配置的 `other.example` 返回 400。

#### Scenario: Host 校验先于 Origin 校验

- **WHEN** 客户端同时携带非法 `Host: evil.example` 与 `Origin: http://evil.example` 请求 `/health`
- **THEN** 响应状态码为 400 且正文为 `Invalid host header`。

### Requirement: 门户校验 Origin 并使用允许来源白名单

门户应用（`/mcp` 子应用路径除外）MUST 在 Host 校验通过后校验 `Origin` 头，并且加载在门户响应上的 CORS MUST 只允许 `server.allowed_origins` 中配置的精确来源，不得使用通配 `*`。没有 `Origin` 头的请求（CLI、Hook、本机脚本、测试）MUST 放行。`Origin` 与本次请求同源（协议、主机、端口三元组一致，默认端口按协议归一化：http 80、https 443，主机大小写不敏感，主机与端口精确匹配）MUST 放行。`Origin` 规范化后属于 `server.allowed_origins` 的请求 MUST 放行，且响应的 `Access-Control-Allow-Origin` 回显该来源。其余 `Origin`（包括字面量 `null`、格式非法、含路径或用户信息、协议不是 http/https；以及未配置时的回环其他端口或其他协议）MUST 被拒绝：带 `Access-Control-Request-Method` 的预检请求返回 400 且不带 `Access-Control-Allow-Origin`；其他实际请求返回 403 且不带 `Access-Control-Allow-Origin`，并 MUST NOT 进入路由或产生任何状态变化。

#### Scenario: 无 Origin 的本机调用放行

- **WHEN** 客户端不带 `Origin` 请求 `/api/site/knowledge?limit=1` 或无请求体 `POST /api/site/core-card/refresh`
- **THEN** 请求返回 200 并正常执行。

#### Scenario: 同源 Origin 放行

- **WHEN** 请求 `Host` 为 `127.0.0.1:8765`、`Origin` 为 `http://127.0.0.1:8765`；或 `Host` 为 `localhost:80`、`Origin` 为 `http://localhost`；或 `Host` 为 `[::1]:8765`、`Origin` 为 `http://[::1]:8765`
- **THEN** 响应状态码为 200。

#### Scenario: 显式配置的来源放行并回显 CORS 头

- **WHEN** `server.allowed_origins` 配置为 `["https://console.example"]`，客户端以 `Origin: https://console.example:443` 请求 `/api/site/knowledge?limit=1`，或以 `Origin: https://console.example` 加 `Access-Control-Request-Method: GET` 预检 `/api/site/runs`
- **THEN** 实际请求返回 200 且 `Access-Control-Allow-Origin` 为 `https://console.example:443`；预检返回 200 且 `Access-Control-Allow-Origin` 为 `https://console.example`、`Access-Control-Allow-Methods` 含 `GET`。

#### Scenario: 外部或其他 Origin 的实际请求返回 403 且无 CORS 头

- **WHEN** 请求 `/api/site/knowledge?limit=1` 携带 `Origin: https://evil.example`、`http://127.0.0.1:9999`、`https://127.0.0.1:8765`、`null`、`https://evil.example/path` 或 `not-a-url`
- **THEN** 每个响应状态码为 403，且响应不包含 `Access-Control-Allow-Origin`。

#### Scenario: 外部或其他 Origin 的预检返回 400 且无 CORS 头

- **WHEN** `OPTIONS /api/site/runs` 携带 `Access-Control-Request-Method: GET` 与 `Origin: https://evil.example`、`null` 或 `http://127.0.0.1:9999`
- **THEN** 每个响应状态码为 400，且响应不包含 `Access-Control-Allow-Origin` 与 `Access-Control-Allow-Methods`。

#### Scenario: 外部 Origin 的无请求体 POST 被拒绝且无副作用

- **WHEN** 客户端以 `Origin: https://evil.example` 发送无请求体的 `POST /api/site/core-card/refresh` 或 `POST /api/site/seed`
- **THEN** 响应状态码为 403，核心卡刷新与种子写入的执行入口均未被调用；同一请求不带 `Origin` 时返回 200 并执行（阳性对照）。

### Requirement: 前端开发模式代理保持同源

`frontend/vite.config.ts` 的 `/api`、`/mcp`、`/llms.txt`、`/health` 代理条目 MUST 保留浏览器 `Host`（`changeOrigin: false`），使经 Vite 开发服务器代理到后端的请求其 `Origin` 与后端收到的 `Host` 同源，从而在默认严格口径下开发模式无需放宽 `server.allowed_origins`。

#### Scenario: Vite 代理不重写 Host

- **WHEN** 检查 `frontend/vite.config.ts`
- **THEN** 四个代理条目均为 `{ target: 'http://127.0.0.1:8765', changeOrigin: false }` 形式。

### Requirement: `/mcp` 子应用保留自身保护且共享配置

门户 Host/Origin 校验 MUST NOT 作用于 `/mcp` 与 `/mcp/` 下的路径；MCP 子应用 MUST 保留其 `TransportSecuritySettings` 的 DNS 重绑定保护、原有拒绝状态码与既有 CORS 行为。MCP 允许的 host/origin 列表 MUST 由 `server.allowed_hosts` / `server.allowed_origins` 与默认回环集合共同生成；生产默认允许列表 MUST NOT 包含测试专用主机名 `testserver`。

#### Scenario: MCP 行为不变

- **WHEN** 客户端以回环 Host 向 `/mcp` 发送 initialize；以 `Host: evil.example` 发送；以 `Origin: https://evil.example` 发送；或发送 `OPTIONS /mcp` 预检 `POST` 且带 `Origin: https://evil.example`
- **THEN** 依次得到 200 与 `serverInfo.name = ai-flywheel`；421 `Invalid Host header`；403 且 `Access-Control-Allow-Origin: *`；200 且 `Access-Control-Allow-Origin: *`。

#### Scenario: MCP 使用共享配置

- **WHEN** `server.allowed_hosts = ["mcp-host.local"]`、`server.allowed_origins = ["https://mcp-client.example"]` 启动应用
- **THEN** 以 `Host: mcp-host.local:8765` 向 `/mcp` initialize 返回 200；携带 `Origin: https://mcp-client.example` 返回 200 且 `Access-Control-Allow-Origin: *`。

### Requirement: 默认配置安全且不含测试主机名

`ServerConfig` 默认值 MUST 为 `allowed_hosts: list[str] = []`、`allowed_origins: list[str] = []`；门户与 MCP 的默认允许集合 MUST NOT 包含 `testserver`。两个配置键 MUST 在 `flywheel.yaml.example`、`README.md` 配置参考与 `docs/SECURITY.md` 中同步说明，并可通过 `flywheel config explain` 查看、在 `FlywheelRuntime.STARTUP_ONLY_PATHS` 中登记为重启后生效。

#### Scenario: 默认值关闭边界

- **WHEN** 构造默认 `ServerConfig()`
- **THEN** `allowed_hosts == []`、`allowed_origins == []`，`testserver` 不在 `allowed_portal_hosts(...)` 与 `allowed_mcp_hosts(...)` 中。

### Requirement: 非回环监听时告警而不静默放行

当 `create_app` 的有效绑定主机（`bind_host` 参数或 `server.host`）不是回环地址（`localhost` 或回环 IP）且 `server.allowed_hosts` 没有任何非空项时，lifespan 启动阶段 MUST 通过 `ai_flywheel.security` logger 打印一条 WARNING，消息中含有配置键 `server.allowed_hosts` 与绑定地址。Host 校验 MUST 照常生效（非回环 Host 返回 400，回环 Host 仍可访问）；回环绑定或已配置 `server.allowed_hosts` 时 MUST NOT 打印该告警。

#### Scenario: 非回环绑定且未配置允许主机名

- **WHEN** 以 `bind_host="0.0.0.0"` 启动应用且 `server.allowed_hosts` 为空
- **THEN** 启动日志包含一条 `ai_flywheel.security` WARNING，消息含 `server.allowed_hosts` 与 `0.0.0.0`，且回环 Host 请求 `/health` 返回 200。

#### Scenario: 回环绑定或已配置时不告警

- **WHEN** 以 `bind_host="127.0.0.1"` 启动；或 `bind_host="0.0.0.0"` 且 `server.allowed_hosts = ["app.example"]`
- **THEN** 不产生 `ai_flywheel.security` WARNING，且回环 Host 请求 `/health` 返回 200。

### Requirement: 测试客户端默认落在回环主机

`tests/conftest.py` MUST 使 `TestClient` 的默认 `base_url` 为回环地址，测试不得依赖生产默认允许列表接受 `testserver`；需要验证 Host/Origin 的测试可显式覆盖 `base_url` 或请求头。

#### Scenario: 现有测试使用默认 TestClient

- **WHEN** 测试构造 `TestClient(app)` 而不传 `base_url`
- **THEN** 请求的 `Host` 为 `127.0.0.1:8765`，通过门户 Host 校验；显式传 `base_url="http://evil.example"` 的测试仍能得到 400。


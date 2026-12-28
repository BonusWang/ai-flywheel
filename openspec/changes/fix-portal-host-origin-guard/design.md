# Design: 门户 Host 校验与跨源白名单

## Context

门户是默认只监听 `127.0.0.1:8765` 的 FastAPI 应用，没有内建账号体系，信任边界是「谁能在本机访问回环端口」。浏览器会经两条路径突破它：跨源页面通过宽松 CORS 读取响应或发无体 POST，DNS 重绑定以恶意域名作 `Host` 绕过同源策略。`/mcp` 子应用已有 `TransportSecuritySettings` 的 DNS 重绑定保护；门户应用此前只有全局 `CORSMiddleware(allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])`，没有任何 Host 校验。

### 合法调用方调查

| 调用方 | 请求路径 | `Host` / `Origin` 现状 | 证据 | 改动后 |
|---|---|---|---|---|
| Web 控制台（`flywheel serve` 自带静态页） | 浏览器同源访问 `/api/site/*`、`/api/events`、`/`、`/assets/*` | 相对 URL（`fetch(url)`、`EventSource('/api/events')`），`Host` 为当前页面回环地址:端口；同源 POST 的 `Origin` 与之一致 | `frontend/src/api.ts:83-90`、`frontend/src/App.tsx:223`、`backend/ai_flywheel/app.py` SPA 托管与 `/api/events` | 放行：`Host` 回环任意端口、`Origin` 同源 |
| 前端开发模式（`npm run dev`） | 浏览器请求 Vite `localhost:5173`，代理 `/api`、`/mcp`、`/llms.txt`、`/health` 到 `127.0.0.1:8765` | 字符串代理简写被 Vite 当作 `changeOrigin: true`，后端收到 `Host: 127.0.0.1:8765` 而 `Origin: http://localhost:5173`（实测），不同源；`Host` 改写后也不再匹配浏览器源 | `frontend/vite.config.ts:22-29`；`frontend/node_modules/vite/dist/node/chunks/dep-Cohbwjf9.js:35041`（字符串目标设 `changeOrigin: true`）；实测回显后端收到 `host=127.0.0.1:18765`、`origin=http://localhost:15173`；改为 `changeOrigin: false` 后实测收到 `host=localhost:15173`、`origin=http://localhost:15173` | 代理条目改为 `{ target, changeOrigin: false }`；`Host` 与 `Origin` 同源（浏览器访问 `127.0.0.1:5173` 时同理） |
| CLI / Hook / 仓内脚本 / 测试 | `flywheel hook-forward` POST `/api/hooks/<client>`；脚本 urllib/httpx 调门户 | 无 `Origin` 头；`Host: 127.0.0.1:8765` | `backend/ai_flywheel/cli.py:82-99`（urllib，未设 Origin）、`tests/conftest.py`（TestClient 默认 `host=testserver`，原先是唯一非回环测试主机） | 无 `Origin` 照常放行；`TestClient` 默认 `base_url` 改为 `http://127.0.0.1:8765`，不进生产白名单 |
| MCP HTTP `/mcp` | JSON-RPC Streamable HTTP POST | 既有 `TransportSecuritySettings` 允许 host：`127.0.0.1:*`、`localhost:*`、`[::1]:*`、`127.0.0.1`、`localhost`、`testserver`；origin：`http://127.0.0.1:*`、`http://localhost:*`、`http://[::1]:*` | `backend/ai_flywheel/app.py` 原 `TransportSecuritySettings`（挂载 `/mcp`）；基线实测：合法 Host+回环 Origin 200 + `ACAO: *`，恶意 Origin POST 403 + `ACAO: *`，恶意 Host 421，恶意预检 200 + `ACAO: *` | 门户中间件跳过 `/mcp`；子应用保留自身校验与通配 CORS；允许列表由共享配置生成，仅移除 `testserver` |
| MCP stdio | `flywheel mcp-stdio` 标准输入输出 | 不过 HTTP | `backend/ai_flywheel/cli.py` `mcp-stdio` | 不受影响 |
| 其他入口 | `/health`、`/llms.txt`、`/api/events` SSE、`/`、`/assets/*` | 与门户同进程同应用；无 `Origin` 或同源 | `backend/ai_flywheel/routes/overview.py:22-35`、`app.py` SSE 与静态托管 | 同一 Host/Origin 边界；无 `Origin` 与同源放行 |
| 非回环监听 | `flywheel serve --host <addr>` | `cli.py` 用 `args.host or cfg.server.host` 启动 uvicorn；默认 `server.host=127.0.0.1`、`server.port=8765` | `backend/ai_flywheel/cli.py:389-398`、`backend/ai_flywheel/config.py:49-53` | `create_app(bind_host=host)`；非回环且 `allowed_hosts` 为空时启动 WARNING 指 `server.allowed_hosts`，Host 校验照常（非回环 Host 400） |

### 现有 MCP 白名单与共享配置

- 原 MCP `allowed_hosts` 硬编码在 `app.py` 的 `TransportSecuritySettings`；`allowed_origins` 同样硬编码。
- 新配置放在 `server.allowed_hosts` / `server.allowed_origins`（`ServerConfig`，默认空列表）。门户与 MCP 使用同一组配置值：
  - 门户默认主机名：`127.0.0.1`、`localhost`、`[::1]`；配置项追加主机名（任意端口，IPv6 自动补方括号）；
  - MCP 默认模式：原列表去掉测试专用 `testserver`，再为每个配置主机追加 `host` 与 `host:*`；
  - 门户默认来源：仅同源；配置项提供精确 origin 白名单；
  - MCP 默认 origin：保留原 `http://127.0.0.1:*`、`http://localhost:*`、`http://[::1]:*`，再追加规范化后的配置 origin。

## Goals / Non-Goals

**Goals**

- 默认配置下不接受非回环 `Host`，不接受跨源 `Origin`，预检不拿走放行的 CORS 头，无体 POST 被拒且无副作用。
- 同源控制台、CLI/Hook/本机脚本、MCP HTTP/stdio、前端开发模式继续可用。
- 实现小、只用 Starlette 现成 `TrustedHostMiddleware` / `CORSMiddleware` 加一层小 ASGI 中间件与纯函数；不引入新依赖。

**Non-Goals**

- 不内建账号体系、登录态或 CSRF 令牌（威胁模型仍以本机单维护者回环部署为前提）。
- 不改变 MCP 子应用的传输安全语义，不改 `/mcp` 路径与路由。
- 不改任何业务路由、数据模型、SQLite 结构、前端页面行为或写入链路。
- 不对 `server.allowed_hosts` / `server.allowed_origins` 做热更新（与 `server.host` / `server.port` 一样列为启动期设置）。

## Decisions

### 1. 中间件位置与顺序

- **采用**：新增 `PortalRequestGuardMiddleware` 作为 `create_app` 最后一个 `add_middleware`（最外层），内部串联 `TrustedHostMiddleware(www_redirect=False)` → `_OriginGuard` → 应用；`/mcp`（含 `/mcp/...`，按 `route_path` 去 `root_path` 前缀判定）直接透传，不经过门户 Host/Origin 校验。
- 原 `CORSMiddleware` 替换为 `PortalCORSMiddleware`：非 `/mcp` 使用 `_NormalizedCORSMiddleware`（`allow_origins` 仅含规范化后的 `server.allowed_origins`，`allow_methods=["*"]`、`allow_headers=["*"]` 保持）；`/mcp` 使用原通配 `CORSMiddleware(allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])`，保持基线行为（基线实测 200/403/200 与 `ACAO: *` 不变）。
- 顺序（由外到内）：`PortalRequestGuardMiddleware` → `supervisor_credential` → `normalize_mcp_path` → `PortalCORSMiddleware` → 路由。非法 Host/Origin 在凭据检查、CORS 与任何路由之前结束；合法请求仍按原顺序经过主管凭据检查。
- **备选：把 Host/Origin 校验放进每个路由或依赖**。拒绝：遗漏新路由即失效；中间件对所有路径统一生效，且能在 404/SPA 兜底之前拒绝。
- **备选：只改 `CORSMiddleware` 的 `allow_origins`，不加 Host 校验**。拒绝：浏览器 `fetch(mode: "no-cors")` / 表单无体 POST 不发或绕过 CORS 响应检查，且 DNS 重绑定不靠 CORS 头；必须服务端拒绝请求。

### 2. 配置项与默认值

- **采用**：`ServerConfig.allowed_hosts: list[str] = []`、`ServerConfig.allowed_origins: list[str] = []`。默认空列表即安全默认（门户只接受回环 Host、只接受同源 Origin）。`EXPLAINED_KEYS` 增加两项（`config explain` 可见）；`FlywheelRuntime.STARTUP_ONLY_PATHS` 增加两项（修改后返回 `restart_required`）。
- **备选：复用单个 `security.allowed_origins` 或嵌套 `server.security` 段**。拒绝：`server.host` / `server.port` 已是同一入口配置，放在 `server` 下更贴近现有结构，且 MCP 共享读取无需新段；新增顶层段还会影响配置热更新分段校验。
- **备选：默认允许回环任意端口的 Origin**。拒绝：任务要求的默认口径是只放行同源与显式配置；跨端口回环调用可通过 `server.allowed_origins` 显式开启（见待拍板判断点）。

### 3. Host 校验

- **采用**：Starlette `TrustedHostMiddleware(allowed_hosts=[...], www_redirect=False)`。默认 `["127.0.0.1", "localhost", "[::1]"]` + 配置追加。实测 `parse_host_header`：`127.0.0.1:8765` → host `127.0.0.1`；`localhost:8765` → `localhost`；`[::1]:8765` → `[::1]`；缺失/非法返回 None → 400。匹配前转小写，端口被剥离（任意端口）。缺失或非法 Host 返回 400 `Invalid host header`。
- **备选：自写 host 解析**。拒绝：Starlette 现成中间件已处理端口、IPv6 字面量与大小写，测试钉住三种回环写法即可。
- **注意**：`www_redirect=False` 避免某个允许主机名的 `www.` 变体触发 307 重定向；`/mcp` 透传，仍由 MCP 子应用返回 421。

### 4. Origin 校验与 CORS

- **采用**：纯函数 `_parse_origin` / `normalize_origin` / `is_same_origin` / `origin_is_allowed`：
  - `Origin` 用 `urllib.parse.urlsplit` 解析，仅接受 `http`/`https`，拒绝用户名密码、路径、查询、片段与 `null`；主机转小写，缺省端口按协议归一化（http=80、https=443）；
  - 同源比较：请求协议（`scope["scheme"]`，默认 http）、`Host` 解析后的主机（去 IPv6 方括号、小写）与端口（缺省按请求协议归一化）逐项等于 Origin 的三元组；
  - 配置来源先规范化，再按规范化值比较（`http://Example.com:80` 与 `http://example.com` 等价）。
- 判定顺序：`Host` 已过 → 无 `Origin` 放行 → 同源放行 → 规范化后属于 `server.allowed_origins` 放行 → 拒绝。
- 拒绝响应：预检（`OPTIONS` 且带 `Access-Control-Request-Method`）返回 400 纯文本 `Disallowed CORS origin`；其他请求返回 403 纯文本 `Disallowed Origin`；两者都不带 `Access-Control-Allow-Origin`，且在最外层直接结束，不进入路由、不产生状态变化。
- 门户 CORS 使用 `_NormalizedCORSMiddleware`，`allow_origins` 仅配置来源；因为白名单判断同样按规范化三元组，显式默认端口写法也能正确回显 `Access-Control-Allow-Origin`。同源请求不需要 CORS 头，浏览器原生放行。
- **备选：预检放过给 `CORSMiddleware` 回答**。拒绝：`CORSMiddleware` 对不允许来源会返回 400，但同源/被拒规则分散在两处；在外部守卫里统一拒绝更清晰，且保证实际请求与预检同一条判定。
- **待拍板判断点（默认是否放行回环其他端口）**：本次默认只放行同源与显式配置。若需要本机其他端口（例如独立前端开发服务器直连）默认放行，可把默认来源扩展为回环任意端口的正则，但任何本机其他 Web 服务/页面都将能读取门户 API；另一种做法保持默认严格、需要者在 `server.allowed_origins` 显式列出（本次采用，且 Vite 代理保留 Host 后无需放宽）。

### 5. 非回环监听

- **采用**：`create_app(..., bind_host: str | None = None)`，默认取 `rt.cfg.server.host`；`cli.py serve` 在 `uvicorn.run` 前解析 `host = args.host or cfg.server.host` 并传给 `create_app(bind_host=host)`。在 lifespan 启动时判断：若 `bind_host` 不是回环（`ipaddress.ip_address(...).is_loopback` 或 `localhost`）且 `rt.cfg.server.allowed_hosts` 去空白后为空，则用 `logging.getLogger("ai_flywheel.security").warning(...)` 打一条 WARNING，写明配置键 `server.allowed_hosts`。校验照常生效：用回环 `Host` 访问仍 200，用非回环 `Host` 访问返回 400。
- **备选：启动时直接拒绝非回环绑定**。不在本次自行采用；后果见待拍板判断点。
- **待拍板判断点（非回环监听且未配置允许主机名）**：
  - 选项 A（本次采用）：按推荐做法，校验照常生效并在启动日志打 WARNING；服务可启动，通过回环 Host 仍可访问，非回环 Host 一律 400，用户需把客户端主机名/IP 加入 `server.allowed_hosts`。后果：不会意外暴露，但远程客户端开箱即被拒，需读日志并按配置键修正。
  - 选项 B：启动时直接拒绝非回环绑定（除非先配 `server.allowed_hosts`）。后果：误配置更早失败、不可能裸露监听；但改变了 `flywheel serve --host` 的既有启动行为，可能打断依赖后续手动配置或反向代理 Host 透传的部署流程。

### 6. MCP 子应用与共享配置

- **采用**：`allowed_mcp_hosts(rt.cfg.server.allowed_hosts)` / `allowed_mcp_origins(rt.cfg.server.allowed_origins)` 生成 `TransportSecuritySettings` 列表；默认 host 模式保留原回环项（`127.0.0.1:*`、`localhost:*`、`[::1]:*`、`127.0.0.1`、`localhost`），origin 保留原 `http://127.0.0.1:*`、`http://localhost:*`、`http://[::1]:*`。`enable_dns_rebinding_protection=True` 不变；`/mcp` 跳过门户校验且保留原通配 CORS。
- **等价性说明**：对回环 Host/Origin 行为、拒绝状态码（Host 421、Origin 403）、响应头的 `ACAO: *` 与预检 200 均与基线实测一致；唯一差异是移除原默认列表里的 `testserver`（测试专用主机名，生产默认不应出现），测试统一改为回环 `base_url`；新增 `server.allowed_hosts` / `server.allowed_origins` 会追加到 MCP 允许列表，扩展而非收紧显式配置。
- **备选：MCP 保持硬编码，仅门户用新配置**。拒绝：会产生两套口径，用户配置远程 Host/Origin 时 MCP 入口无法共用。

### 7. 测试与开发代理

- **采用**：`tests/conftest.py` 在导入时把 `fastapi.testclient.TestClient.__init__` 的默认 `base_url` 改为 `http://127.0.0.1:8765`，现有 28 个测试文件的 `TestClient(app)` 自动落在回环 Host；需要测 Host/Origin 的测试显式传 `base_url` / `headers`。测试专用主机名不进入 `ServerConfig` 或 MCP 默认列表。
- **备选：逐个测试文件传 `base_url` 或给测试配置加 `allowed_hosts=["testserver"]`**。前者改动面大且易漏；后者要求测试运行时构造配置，但多数现有测试用 `load_config(base_dir=tmp_path)` 或直接 `FlywheelConfig()`，仍须逐处改。conftest 默认值只影响测试客户端，不影响生产。
- **采用**：`frontend/vite.config.ts` 四个代理项显式 `changeOrigin: false`，保留浏览器 `Host`；测试读取配置文件钉住四个条目，实测代理后 `Host` 与 `Origin` 一致。
- **备选：在 `server.allowed_origins` 中默认加入 `http://localhost:5173`**。拒绝：把开发端口写进生产默认白名单，且只覆盖固定端口；保留 Host 才是真正让代理请求同源。

## 验证方式与证据等级

- 基线（修复前）临时 `flywheel serve` 真实 HTTP 探测：第 5/6/7/8 条全部放行（`OPTIONS` 200 + `ACAO: *`；`GET /api/site/knowledge?limit=1` 200 + `ACAO: *`；无体 `POST /api/site/core-card/refresh` 200 且核心卡 mtime 变化；`Host: evil.example` 200）【real】。
- 修复后同组探测：第 1–10 条逐条记录（见 `evidence.md` 与 PR 正文）；IPv6 回环实际监听 `--host ::1` 请求 200；`--host 0.0.0.0` 无配置启动日志含指向 `server.allowed_hosts` 的 WARNING 且非回环 Host 400【real】。
- 新增 `tests/test_portal_host_origin_guard.py` 覆盖 Host 正反样本、Origin 无/同源/配置/外部/null/跨端口/畸形、预检、无体 POST 无副作用、MCP 不变、共享配置、非回环告警、Vite 代理配置【test】。
- 全量 pytest、`scripts/verify_repo.py`、`openspec validate --all --strict` 结果记入 `evidence.md` 与 PR 正文【test】。

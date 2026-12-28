<div align="center">

# AI Flywheel

**面向多 AI 编码工具的本地优先治理与进化控制面**

*开工查规矩 · 完工交证据 · 沉淀经审批 · 经验抗腐烂*

<p>
  <a href="./CHANGELOG.md"><img src="https://img.shields.io/badge/version-v1.2.1-146c76?style=flat-square" alt="Version v1.2.1" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Frontend-React%2019%20%2B%20TS-146c76?style=flat-square&logo=react&logoColor=white" alt="React 19 + TypeScript" />
  <img src="https://img.shields.io/badge/Protocol-MCP%20(7%20Tools%20%C2%B7%204%20Resources)-0f766e?style=flat-square" alt="MCP" />
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-4b5563?style=flat-square" alt="MIT License" /></a>
</p>

<p>
  <a href="#3-分钟快速开始">快速开始</a> ·
  <a href="#控制台预览">控制台预览</a> ·
  <a href="#多端原生接入">多端接入</a> ·
  <a href="#工作原理">工作原理</a> ·
  <a href="#cli-与配置参考">CLI 与配置</a> ·
  <a href="#文档导航与验收门禁">文档与验收</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/screenshots/console-home-dark.png" />
  <source media="(prefers-color-scheme: light)" srcset="./docs/screenshots/console-home-light.png" />
  <img src="./docs/screenshots/console-home-light.png" alt="AI Flywheel 4 空间异常决策控制台首页" width="100%" />
</picture>

</div>

---

**AI Flywheel** 是一个运行在本机的 **AI 协作治理与进化控制面**。它通过标准 **MCP** 与可选的轻量转发 Hook 旁路接入 **Claude Code、Codex、Antigravity、Claude Desktop** 等编码工具，将日常协作沉淀为人类可读、可进 Git 的本地 Markdown 知识笔记、避坑规则与 `SKILL.md`。

与常见“只管往里存”的记忆工具不同，AI Flywheel 同时把关三件事：**执行前的规则提醒与交付证据校验、后台分阶段受控审批写入，以及面向长期使用的规则上限与定期蒸馏清理。**

---

## 为什么做 AI Flywheel

长期高频使用 AI 编码工具时，常见障碍往往集中在三个环节：

| 常见问题 | 根因 | AI Flywheel 的做法 |
|---|---|---|
| **同类错误反复出现，口头汇报完成** | 规则散落在旧对话里，新会话读不到；交付时缺少结构化验真门槛 | 开工通过 `flywheel_preflight_activate` 下发行为契约与命中规则；完工通过 `flywheel_record_outcome` 按 `real / test / static / unknown` 校验实证 |
| **记忆库越攒越杂，新旧规则互相打架** | 闲聊与一次性报错全量入库，旧经验长期不失效，新例外直接覆盖旧规则 | 两级噪音初筛 + 错题观察池（同类失误满 3 次晋升）+ 活跃规则 15 条上限 + 分歧反例保留 + 30/90/180 天衰减与周五蒸馏 |
| **不敢放权让后台模型直接改笔记与 Skill** | 担心密钥泄露、目录写乱、误改已有 `SKILL.md` 或静默回退产出脏数据 | P02 / P03 严格只读，审批后由 P04 统一受控写入；写前密钥与 Schema 门禁拦截；`SKILL.md` 只做尾部追加；安全阀保留最终否决权 |

### 与 AI Memory / 向量检索引擎的关系

AI Flywheel 定位在上下文数据库与记忆引擎（如 OpenViking、Mem0）的上游控制面，二者是互补关系，可以单独使用也可以串联：

| 维度 | 上下文数据库 / Memory 引擎 | AI Flywheel（治理与进化控制面） |
|---|---|---|
| **关注重点** | 存得全、召回准、压缩上下文 | 防复发、控写入、验证据、抗腐烂 |
| **写入方式** | 低摩擦异步抽取并写入内部库 | 初筛 → 路由校验 → 隐私拦截 → 人工审批 → 原子落盘 |
| **执行期约束** | 提供上下文召回，不约束交付质量 | 开工预检下发规矩，完工按实证等级拦截放行 |
| **资产形态** | 收敛在引擎内部索引中 | 零锁定：直接写入人类可读、可进 Git 的 Markdown / Obsidian / `SKILL.md` |

需要大规模语义检索时，可以把 AI Flywheel 治理后的 Markdown 目录交给外部检索引擎做只读索引，保持职责分离。

---

## 3 分钟快速开始

### 环境要求

- **Python 3.11+**
- **Node.js 20+**（仅首次构建前端静态资源时需要）

### 1. 安装并构建前端

```bash
git clone https://github.com/BonusWang/ai-flywheel.git
cd ai-flywheel

python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"

cd frontend
npm install
npm run build
cd ..
```

### 2. 自检并启动本地服务

```bash
flywheel doctor           # 只读环境与配置自检
flywheel config explain   # 查看核心配置生效值与来源（default / yaml / env）
flywheel serve --seed     # 写入示例数据并启动控制面、API 与 MCP 服务
```

启动后默认开放三个本地入口：

- **Web 控制台**：`http://127.0.0.1:8765`
- **MCP Streamable HTTP**：`http://127.0.0.1:8765/mcp`
- **Agent 发现文档**：`http://127.0.0.1:8765/llms.txt`

### 3. 一键接入 AI 客户端

向导默认以只读 `dry-run` 预览变更，确认无误后加 `--apply` 自动备份并幂等合并配置：

```bash
flywheel init-client claude-code
flywheel init-client codex --apply
```

如果客户端仅支持 `stdio`（例如 Claude Desktop），直接运行 `flywheel mcp-stdio` 即可。

---

## 控制台预览

新版控制台按「4 空间异常决策工作台」组织信息，平时后台按计划运行，只在需要你拍板时出现。四个一级空间共用统一版心与浅色 / 深色 / 跟随系统三态切换，同时适配宽屏桌面与 390px 移动端：

| 空间 | 路由 | 核心用途 |
|---|---|---|
| **今日** | `/` | 单栏行动台：顶部运行脉搏直通定时与速查卡弹窗；「待我拍板」卡片支持**原地拉起 980px 分栏审批抽屉**而不跳页；下方只保留待整理队列、活跃规则槽位、实测交付率三项指标与最近一批精简结论 |
| **沉淀** | `/runs` | 默认只聚焦「待整理（含死信）」队列，历史态收进下拉筛选，手工补录与重筛收进页头 `···` 菜单；批次行直出结论摘要，将 8 阶段进度、初筛漏斗、模型 Token 用量与审计事件折叠进「技术诊断」 |
| **规则与规矩** | `/rules` | 4 个高信噪页签：**避坑规则**（默认活跃/停放、15 条槽位条与只读审计）、**执行规矩**（60/40 纯 YAML 语法高亮编辑 + 实时预览）、**待拍板**（聚合高危错题、开放分歧与孤立线索）、**知识保鲜**（只管理知识笔记保鲜期：待复核 / 有效 / 已归档，页签数字只算待复核笔记） |
| **设置** | `/settings` | 3 个页签收口所有系统设置：**调度与审批**（热重载 Cron、漏跑补跑可观测、智能审批分层 + 四道安全阀、周五蒸馏与底部守护状态）、**目录、模型与通道**（笔记库、外部策略/Skill、模型与飞书/Webhook）、**客户端接入** |

> 历史路径（`/automations`、`/scheduler`、`/about`、`/workflows`、`/policies`、`/connect`、`/adapters` 等）均通过 `history.replaceState` 自动跳转至对应新视图，侧栏底部常驻版本号、实时同步状态与 `llms.txt` 入口。

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="./docs/screenshots/console-approval-drawer.png" alt="原地 980px 分栏批次审批抽屉" />
      <p align="center"><sub><strong>原地分栏审批抽屉</strong> · 逐项预览拟落盘 Markdown、敏感原因提示与 <code>⌘↵</code> 放行</sub></p>
    </td>
    <td width="50%" valign="top">
      <img src="./docs/screenshots/console-policy-yaml.png" alt="60/40 纯 YAML 策略编辑器与注入预览" />
      <p align="center"><sub><strong>纯 YAML 策略工坊</strong> · 语法着色、中文软换行、可改行标示与服务端实时注入预览</sub></p>
    </td>
  </tr>
</table>

---

## 多端原生接入

AI Flywheel 将客户端会话主档（`sessions`）与流水线任务队列（`distill_queue`）解耦，按各工具的真实生命周期做无噪音入队与自动撤回：

| 客户端 | 接入方式 | 沉淀入队与撤回策略 |
|---|---|---|
| **Codex** | MCP HTTP + 归档目录扫盘 + 轻量 Hook | **严格归档制**：仅同步 `archived_sessions/` 归档会话或 MCP 显式声明；移出归档自动撤回，续聊后再归档按 `rev + 1` 增量入队 |
| **Claude Code** | MCP HTTP + `SessionEnd` / `SessionStart` Hook | **退出触发制**：`SessionEnd` 经三级硬筛后入队；`SessionStart(resume)` 或续聊时自动撤回，避免半成品噪音 |
| **Antigravity** | MCP HTTP + 原生 `transcript.jsonl` 扫盘 + Hook | **静默窗口制**：跳过工具噪音行，默认静默 900s 后被动入队；续聊再次静默触发增量版本并继承原有声明 |
| **Claude Desktop / 其他 MCP 客户端** | `flywheel mcp-stdio` 或 Streamable HTTP | 通过标准 MCP 工具显式登记、入队、查询与验真 |

所有接入客户端均可随时调用 `flywheel_session_intent` 声明显式意图：`enqueue`（高优入队）、`hand_distilled`（手工沉淀后回调登记，支持 `governance_only` 仅提炼规则/分歧不重复写笔记）、`opt_out`（永久不沉淀）或 `withdraw`（撤回排队）；也可通过 `flywheel_ingest_session` 提交脱敏后的 `structured_brief` 优先送审。

---

## 工作原理

### 3+1 生态边界

![AI Flywheel 3+1 Ecosystem Architecture](./docs/architecture.svg)

整个仓库严格遵守四层边界，避免引擎状态、个人配置与知识资产混在一起：

1. **客户端网关与分发层（Non-SSOT）**：负责协议转发、模型路由与静态资源分发，不持有任何审批决策或知识写入事实源。
2. **AI Flywheel 引擎（Decision SSOT）**：托管 P00–P07 状态机、证据门禁、规则/错题/分歧台账、SQLite + FTS5 索引与控制台；可选的 Wiki Schema 校验（`plugins/wiki_schema/`）与飞书交互审批（`plugins/feishu/`）物理隔离在 `backend/ai_flywheel/plugins/` 下，受 AST 架构测试强守护。
3. **外部策略与装备仓（可选）**：通过 `profile.override_dir` 只读挂载个人策略，本机微调以纯 YAML 落在 `data/policies/*.yaml`（零数据库写锁），`SKILL.md` 更新仅允许尾部追加。
4. **挂载知识库（本地 Markdown / Obsidian）**：默认零配置使用 `./data/knowledge`，也可指向任意本地 Git 管理的 Markdown 目录。

### 执行期闭环（7 Tools + 4 Resources）

- **任务前**：调用 `flywheel_preflight_activate` 下发反偷懒契约、个人协作偏好、命中避坑规则及历史反例并签发不可变预检回执；客户端也可直接读取 4 个只读 MCP Resource：`flywheel://core-card`（≤200 行随身速查卡）、`flywheel://policies/active`、`flywheel://rules/active`、`flywheel://runs/latest`。
- **任务中**：遇到连续失败、高危操作或规则复发时，由 `flywheel_report_signal` 记入复盘队列；轻量 `UserPromptSubmit` Hook 负责向会话注入统一 `session=<client>:<session_id>` 标识，保证 MCP 声明与本地归档一致。
- **任务后**：调用 `flywheel_record_outcome` 提交结构化验收结果——声明 `status=success` 须满足必填检查项，`real + pass` 必须附带真实输出或运行证据，并同步续期引用过的知识笔记。

### 后台 P00–P07 受控进化流水线

每个阶段都有明确的副作用边界，写越界即视为缺陷：

| 阶段 | 名称 | 允许写入范围 | 说明 |
|---|---|---|---|
| `P00_PREPARE` | 准备与对账 | 批次记录、审计事件 | 一级 0-Token 硬筛与归档对账，不触碰知识库 |
| `P01_BEGIN` | 独占启动 | 批次独占锁 | 抢占独占锁并按上下文预算准入待审会话 |
| `P02_REVIEW` | 全文审查 | **仅批次记录** | **严格只读**：过滤闲聊，提炼错题与分歧候选（不直接入库） |
| `P03_ROUTE_PLAN` | 路由与写入计划 | **仅批次记录** | **严格只读**：无信号时零成本短路；依据 `.wiki-schema.md` 生成写入计划 |
| `P04_WRITE_VERIFY` | 受控写入与验收 | **唯一受控写入阶段** | 审批后执行隐私门 → Schema 门 → 原子写盘与回读校验 → 单次增量 FTS5 同步；开启 `auto_git_commit` 时仅对本批文件做本地 `git commit`（不推送） |
| `P05_SETTLE` | 台账与队列结算 | 会话状态、队列、速查卡 | 幂等结算会话与复盘队列；`weekly / both` 阶段执行周五蒸馏并刷新速查卡 |
| `P06_REPORT` | 机器报告与摘要 | 批次摘要 | 生成结构化运行报告，不触碰知识库 |
| `P07_DELIVER` | 交付与终态释锁 | 通知记录、独占锁 | 发送通知或审批卡片，在终态释放独占锁 |

> **失败与拒绝契约**：任一阶段失败时，下游阶段标记 `SKIPPED`、已准入会话退回 `pending`、锁释放且批次终态为 `FAILED`；审批被拒终态为 `CANCELLED`，与部分落盘的 `PARTIAL` 严格区分。

### 抗熵增治理与工程护栏

- **高位格规则控制**：活跃规则默认上限 `max_active_rules = 15`，新建规则需说明 `why` / `apply_when` 并拦截单项目专属规则混入全局库；普通失误按根因聚类满 3 次晋升，高危沉默错误可先试运行；低收益规则转入 `parked` 盲测观察，期满无复发自动退场；复测例外记入 `dissent_records`，保留规则演进时间线而非静默覆盖。
- **知识保鲜与周五蒸馏**：知识卡片按 `volatile`（30 天）/ `evolving`（90 天）/ `evergreen`（180 天）管理有效期，在真实任务中通过 `real` 引用自动续期；支持只读预览与执行周五蒸馏，清理零命中试运行规则与超期零助益台账卡片。
- **全链路隐私与无损写入**：统一由 `core/privacy.py` 脱敏 `<private>...</private>` 块并拦截密钥/Token，含敏感信息的模型回包不进入本地缓存；支持 4 类项目领域页按章节/按表增量合并；`SKILL.md` 更新以旧文件逐字节为前缀并做 SHA-256 回读核验。
- **可观测与反静默回退**：`api` / `cli` 模式下模型输出不可用时直接失败并保留诊断与 Token 用量，不会静默切回本地启发式；回复仅在通过语义校验后写入缓存；`safety_valves.auto_approve_writes = false` 会将 `auto` 降级为 `smart`；`serve` 模式自带崩溃恢复与上海时区宽限期内漏跑补跑；`flywheel hook-forward` 仅依赖标准库并带 2.5 秒墙钟上限，服务离线时失败开放不阻塞编码客户端。

---

## CLI 与配置参考

### 常用 CLI 命令

| 命令 | 用途 |
|---|---|
| `flywheel serve [--seed] [--host ...] [--port ...]` | 启动 Web 控制台、REST/SSE API、MCP HTTP 与后台调度守护 |
| `flywheel mcp-stdio` | 以标准输入输出模式运行 MCP Server（供 Claude Desktop 等使用） |
| `flywheel run [--phase auto\|daily\|weekly\|both]` | 手动触发一轮 P00–P07 沉淀流水线 |
| `flywheel seed` | 写入干净的内置演示数据 |
| `flywheel init-client <client> [--apply]` | 为 `claude-code` / `codex` / `claude-desktop` / `antigravity` 生成或合并接入配置 |
| `flywheel doctor [--json]` | 只读环境、目录与配置健康自检（零写盘） |
| `flywheel config explain [--json]` | 逐项展示核心配置生效值与来源（凭据仅显示是否已配置） |
| `flywheel audit-rules [--json]` | 只读评估全库规则健康度与留存/停放/合并建议（零写库） |
| `flywheel hook-forward <client> [--url ...]` | 极薄失败开放 Hook 转发器（标准库实现，不加载 Web 与模型栈） |
| `flywheel feishu-check [--url ...]` | 验证运行中 `serve` 实例的飞书交互卡片审批链路 |

<details>
<summary><strong>外部挂载与核心配置示例（<code>flywheel.yaml</code>）</strong></summary>

复制 [`flywheel.yaml.example`](./flywheel.yaml.example) 为 `flywheel.yaml`（已加入 `.gitignore`），即可无侵入挂载私有策略、本地 Skills、Obsidian / Markdown 知识库与 OpenAI 兼容模型：

```yaml
server:
  host: "127.0.0.1"
  port: 8765
  allowed_hosts: []                               # 可选：回环之外允许访问门户的主机名（任意端口）
  allowed_origins: []                             # 可选：同源之外允许跨域调用 API 的精确来源

profile:
  override_dir: "/path/to/your-private-profile"   # 可选：只读挂载个人策略覆盖包

capabilities:
  skills_dirs:
    - "/path/to/your-skills"                      # 可选：本地 SKILL.md 目录

sessions:
  codex_archive_sources:
    - client: "codex"
      path: "~/.codex/archived_sessions"
      glob: "**/*.jsonl"
  scan_quiet_window_seconds: 900                  # Antigravity 等无归档目录工具的静默窗口（秒）
  queue_max_item_chars: 24000                     # 超长上下文瘦身后单片字符上限
  queue_max_retries: 3                            # 队列项失败重试上限（超限转死信）

knowledge_sink:
  type: "local_markdown_wiki"                     # builtin_kb | local_markdown_wiki
  root: "/path/to/your-wiki"                      # 指向任意本地 Markdown / Obsidian 目录
  auto_git_commit: false                          # 可选：P04 写完后仅提交本批写入文件到本地 Git（不 push）
  postflight_hook_script: ""                      # 可选：写后自定义校验钩子

delivery:
  webhook:
    enabled: false                                # 可选：通用脱敏 Webhook（支持 HMAC-SHA256 签名）
    url: ""
    secret: ""                                    # 也可通过 FLYWHEEL_WEBHOOK_SECRET 注入
    notify_on_fyi: false

workflow:
  approval_mode: "smart"                          # smart | always | auto（代码默认 always）
  max_domain_writes_per_run: 8                    # 单批领域页增量落盘配额
  misfire_grace_seconds: 14400                    # 定时漏跑补跑宽限窗口（默认 4 小时）
  catchup_missed_schedule: true                   # serve 模式宽限期内自动补跑一次
  friday_weekly_enabled: true

runner:
  mode: "api"                                     # dry_run | api | cli
  api:
    base_url: "http://127.0.0.1:8000/v1"          # 任意 OpenAI 兼容端点
    model: "your-model"                           # 默认模型（也可按阶段拆分 review_model / plan_model）
    review_model: ""                              # 可选：P02 审查模型
    review_reasoning_effort: ""
    plan_model: ""                                # 可选：P03 规划模型
    plan_reasoning_effort: ""
    p02_session_char_limit: 16000                 # P02 单会话保头保尾字符预算
    timeout_seconds: 240
    transport_retries: 1

safety_valves:
  auto_approve_writes: false                      # 最终否决权：false 会将 auto 降级为 smart
  model_execution_enabled: null
```

> **门户 Host / Origin 边界**：门户与 MCP 入口默认只接受回环 Host（`127.0.0.1`、`localhost`、`[::1]`，任意端口）；其他 Host 返回 400。请求不带 `Origin`（CLI、客户端 Hook、本机脚本）照常放行；带 `Origin` 时只放行与请求同源（协议、主机、端口一致）或在 `server.allowed_origins` 中显式列出的精确来源，其他来源（含 `null`）的实际请求返回 403、预检返回不带 CORS 放行头的 400。`server.allowed_origins` 默认不跨端口放行本机其他端口；`npm run dev` 的前端开发代理保持浏览器 Host（`changeOrigin: false`），因此仍按同源放行。`flywheel serve --host` 绑到非回环地址且未配置 `server.allowed_hosts` 时，校验照常生效，并在启动日志打印一条 WARNING 指明该配置键。

</details>

<details>
<summary><strong>可选集成：飞书交互卡片审批</strong></summary>

支持在飞书私聊卡片上直接批准、仅批准常规项或取消整批写入，执行结果自动回写到同一张卡片；链路未通过自检时自动降级为纯文本通知：

```yaml
delivery:
  feishu_cli:
    enabled: true
    command: "lark-cli"        # 需要 lark-cli >= 1.0.64
    identity: "bot"
    user_id: "ou_xxx"          # 私聊接收人 open_id
    notify_on_fyi: false
    interactive: true
    approver_open_ids: []      # 额外审批人（默认 user_id 本人可批）
```

**首次启用三步：**

1. 在飞书开发者后台为应用订阅「卡片回传交互」（`card.action.trigger`，长连接模式）并发布版本。
2. 重启 `flywheel serve`。
3. 运行 `flywheel feishu-check`（或在控制台「设置 → 目录、模型与通道」一键自检）并在测试卡上点击确认。

> 仅配置的审批人在目标消息上的首次点击生效；敏感写入附带内容哈希与摘录并提示“摘录不等于全文”；同一飞书应用的卡片监听仅允许一个活跃 `serve` 实例。

</details>

---

## 非目标（刻意不做什么）

- **不做重型向量数据库或文档解析器**：内置 SQLite FTS5 只做零依赖轻量兜底，不内嵌 Embedding 运维、PDF/PPT 解析或代码 AST 索引。
- **不做全量聊天记录黑盒记忆库**：只沉淀高信号的工程经验、防复发规则与可复用 Skill，不追求记住所有日常闲聊。
- **不做通用 Agent Runtime 或聊天客户端**：保持无侵入旁路控制面定位，让你继续使用习惯的 AI 编码工具。

---

## 文档导航与验收门禁

本仓库采用 **OpenSpec** 规格驱动开发（`openspec/specs/` 为现行基线，`openspec/changes/` 管理演进变更）：

| 文档 | 内容说明 |
|---|---|
| [`AGENTS.md`](./AGENTS.md) | 包依赖方向、唯一事实源、P00–P07 副作用契约、8 条不可协商护栏与跨层核对清单 |
| [`docs/PRODUCT.md`](./docs/PRODUCT.md) | 产品定位、范围边界（In Scope / Non-Goals）与演进取舍原则 |
| [`docs/SECURITY.md`](./docs/SECURITY.md) | 威胁模型：可信边界、安全红线、明确非威胁与变更校验底线 |
| [`docs/methodology.md`](./docs/methodology.md) | 证据分级、规则晋升与抗熵增方法论说明 |
| [`docs/data-model.md`](./docs/data-model.md) · [`docs/schema.sql`](./docs/schema.sql) | SQLite 数据模型说明与权威 DDL |
| [`docs/architecture-governance/ADR.md`](./docs/architecture-governance/ADR.md) | 架构治理与插件隔离决策记录 |
| [`docs/glossary.md`](./docs/glossary.md) | 核心术语与状态名词表 |
| [`CHANGELOG.md`](./CHANGELOG.md) | 版本演进历史与迁移说明 |

提交或验收前，使用仓库内置门禁脚本一次性校验公开仓卫生、OpenSpec 规格、全量单元测试（含跨层与插件隔离架构不变量）以及前端构建；改动写入链路、API、CLI 或脚本时，再运行隔离的运行期烟测（临时 base-dir 与空闲端口，不接触运行中的服务与真实数据）：

```bash
python scripts/verify_repo.py --core-only  # 快速内核门禁（跳过 tests/plugins）
python scripts/verify_repo.py              # 全量后端门禁（含 Wiki Schema 与飞书插件套件）
python scripts/verify_repo.py --frontend   # 全量门禁 + 前端构建
python scripts/verify_smoke.py             # 隔离运行期烟测：真实 CLI / serve / MCP，空闲端口与临时数据目录
```

完整验证流程（跑什么、失败怎么读、证据等级怎么报）见 [`.claude/skills/verify/SKILL.md`](./.claude/skills/verify/SKILL.md)。

---

## License

[MIT](./LICENSE)

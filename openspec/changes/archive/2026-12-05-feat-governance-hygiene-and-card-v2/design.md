# Design: 治理降噪、规则验证闭环与卡片适配器 v2

## 1. 规则晋升与会话级增量预检

- **触发词提取**：以标点、空白、常见虚词/连接词切分标题短语，保留英文/标识符 token 与完整中文短语，彻底替代定宽 2~6 字滑窗切分。备选方案是引入外部分词库（如 jieba），但会增加运行依赖；纯正则短语切分零依赖且确定性可测。
- **会话级预检去重**：查询 `preflight_receipts` 中同一 `session_key` 的历史记录，收集已注入模式与规则 ID 集合。首轮完整注入；续轮不重注偏好卡与已覆盖模式（仅 `baseline -> execution` 升级时补注执行段），且跳过同会话已展示规则。`session_id` 为空时保持全量注入，保证无状态调用兼容。

## 2. 硬门禁分层顺序与短词边界

- **高危先于重试豁免**：`ThinHookProcessor._handle_pre_tool` 先对 `is_command_tool` 命中的命令执行工具做 `high_risk_patterns` 观察，再对非良性工具执行 `retry_breaker`。即使私有配置在 `ignore_tools` 放宽了某命令工具，高危命令观察仍不被静默吞掉。
- **短词边界匹配**：`is_benign_tool` 对长度 `<= 4` 且无下划线/连字符的 `extra_ignore` 词（如 `read`、`glob`、`grep`）仅做精确或 `__token`/`_token` 边界匹配，防止误命中 `thread_exec_command` 之类无关工具名。

## 3. P02 规则回溯验证与分歧校验

- **只读与写边界**：P02 仅读取 `preflight_receipts` 中本批会话命中过的活跃规则并附入可选参数 `preflight_rules`（兼容未声明该参数的旧 runner）；`rule_evaluations` 仅作为候选存入 P02 节点载荷。审批后在 P04 结算：非源会话且有证据的 `passed` 推进 `natural_pass_count` 并由 `unverified_active` 升至 `verified_active`；`violated` 触发复发降级。
- **观察与分歧降噪**：P04 写库前拒绝 `green_minor` 错题观察与不存在于 `rules` 表的 `target_type="rule"` 分歧；`add_dissent_record` 对 `open` 状态分歧按目标与标准化声明去重。

## 4. 项目映射与卡片适配器 v2

- **公开仓脱敏边界**：公共代码与 `flywheel.yaml.example` 只定义 `workspace_project_rules` 通用结构与脱敏示例；用户私有项目映射与派单过滤前缀统一放在外部 `profile.override_dir/project_mappings.yaml`，启动/加载时合并读取，缺失或损坏时安全回退。
- **T5 / T5b / 事故卡**：`t5_adapter.py` 改为逐行状态机保留代码块与表格、按 H2 语义段映射（兼容旧 v4 五段与新 v5 四段）且不合成占位句子；注册 `project-practice-lite`（T5b，≤20 行三段式）；事故卡按目录已有 `NNN-` 最大编号递增分配，并扫描活跃事故卡 `sources` 做同会话防重。

## 5. 验证策略

- **自动测试【test】**：`tests/test_governance_hygiene_and_card_v2.py` 全覆盖 7 项能力与边界用例，加全量 `python scripts/verify_repo.py` 与 `openspec validate --all --strict`。
- **真实验证【real】**：加载真实 `flywheel.yaml` 与外部 `override_dir` 验证项目映射、硬门禁行为与首轮/续轮 `preflight` 实测输出。

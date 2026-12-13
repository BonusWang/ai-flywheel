# session-review-contract Delta Specification

## ADDED Requirements

### Requirement: P02 错题根因键复用输入

系统 SHALL 把当前 `observing` 状态的错题观察精简清单注入 P02 提示词，引导审查方对同根因错题复用既有 `root_cause_key`，使复发在同一观察记录上累加，而不是每批新建一条。

- P02 编排 MUST 只读读取 `status="observing"` 错题观察池，并将最多 30 条精简清单作为可选关键字参数 `existing_observations` 传给审查执行器；三个执行器（API、CLI、启发式）MUST 接受该参数，缺省为 `None`。
- 清单非空时，提示词渲染器 MUST 追加复用指令，并在输入 JSON 中携带 `existing_observations`：最多 30 条（渲染器层截断上限），每条 MUST 只含 `root_cause_key`、`title`、`severity_grade`、`occurrence_count` 四个字段；`title` MUST 经隐私 / 密钥脱敏并截断至不超过 60 字。
- 清单为空或未提供时，P02 提示词 MUST 与改造前逐字节一致，输入 JSON MUST NOT 出现 `existing_observations` 键。
- 清单非空时，提示词 MUST 明确要求：本次发现的错题若与既有条目根因一致，必须精确复用该条目的 `root_cause_key`；确属全新根因才可新建短 kebab-case key。
- P02 MUST 保持只读：读取观察池不得写库；错题落库仍由 P04 在审批通过后执行。
- 编排 MUST 兼容不接受 `existing_observations` 的旧版 runner：此类 runner 的调用方式 MUST 与改造前一致，不得因新关键字失败。

#### Scenario: 没有既有错题时提示词不变
- **WHEN** `existing_observations` 为 `None` 或空列表
- **THEN** P02 提示词与改造前逐字节一致，且输入 JSON 不含 `existing_observations` 键

#### Scenario: 注入精简清单与复用指令
- **WHEN** 向提示词渲染器传入 35 条 `observing` 错题
- **THEN** 提示词携带传入列表中的前 30 条，每条只有 `root_cause_key`、`title`、`severity_grade`、`occurrence_count` 四个字段；超长 `title` 截断至 60 字以内，凭据与 `<private>` 内容被脱敏；提示词包含「根因一致必须精确复用既有 key」的指令

#### Scenario: 同根因复发在 P04 累加
- **WHEN** 观察池已有 `root_cause_key = "pool-limit-too-small"` 且 `occurrence_count = 1`，P02 对另一会话的同类错题复用该 key，批次审批通过
- **THEN** P04 落库后该观察记录的 `occurrence_count` 变为 2，`session_keys` 同时包含新旧会话，不新建同根因记录

#### Scenario: 只提供观察中的错题
- **WHEN** 观察池同时存在 `observing` 与 `archived` 状态的错题
- **THEN** P02 提示词的 `existing_observations` 只包含 `observing` 状态的条目

#### Scenario: 旧版 runner 不认识新参数
- **WHEN** 编排使用的 runner 的 `review_sessions` 不接受 `existing_observations`
- **THEN** 编排按原签名调用该 runner，P02 正常完成，不因新关键字失败

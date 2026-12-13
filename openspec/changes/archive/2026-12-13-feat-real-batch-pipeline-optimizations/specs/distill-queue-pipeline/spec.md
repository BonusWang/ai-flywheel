# distill-queue-pipeline Delta Specification

## ADDED Requirements

### Requirement: WAL 同步级别与归档对账零写快路径

系统 SHALL 在 WAL 模式下为每条 SQLite 连接启用 `PRAGMA synchronous=NORMAL`，并为未变更的归档文件提供零写库、零全文读取的幂等快路径，同时确保 P00 汇报真实待审总量。

- `FlywheelDB._open_connection()` MUST 为每条连接执行 `PRAGMA synchronous=NORMAL;`。
- `reconcile_codex_archives()` MUST 将预解析元数据透传给 `on_archive(..., pre_parsed_meta=...)`，避免对同一 JSONL 重复解析。
- `_on_archive_locked()` 在文件 `(path, mtime_ns, size)` 与已记录快照一致且 `_is_unchanged()` 为真时，MUST 直接返回 `unchanged`，不执行 `upsert_session` 也不读取完整会话文本；当文件被改写或队列项被撤回时快路径 MUST 自动失效。
- `P00_PREPARE` 的摘要与 payload MUST 汇报真实的 `queued_total`，不被 `limit=50` 截断。

#### Scenario: 未变更归档文件在二次对账时命中零写快路径
- **WHEN** 同一归档 JSONL 文件完成首次入队后未发生修改，再次执行 `reconcile_codex_archives()`
- **THEN** 返回 `unchanged=1`，且 `upsert_session` 与 `_session_text` 调用次数均为 0；撤回或追加内容后再次对账正常重新入队

#### Scenario: 队列积压超过 50 条时 P00 报告真实待审数量
- **WHEN** 队列中存在 55 条 `queued` 项并启动批次
- **THEN** `P00_PREPARE` payload 中 `queued_total == 55`，摘要显示真实待审查数量而非截断值 50

### Requirement: Open Retro 会话极短碎片硬底线

系统 SHALL 为带 `has_open_retro=True` 的会话施加最低有效长度底线，防止不足 150 字符的空洞碎片绕过初筛挤占高优批次名额。

- 当 `char_len < min(150, cfg.min_chars)` 时，即使 `has_open_retro=True`，`triage_session` MUST 拒绝准入并返回 `too_short_or_empty`。
- 长度在 `[150, cfg.min_chars)` 之间且带 `has_open_retro=True` 的实质复盘会话仍 MUST 允许准入。

#### Scenario: 极短 open retro 碎片被初筛拦截
- **WHEN** 一条不足 150 字符的极短会话带有未关闭的 retro 项进入 `triage_session`
- **THEN** 返回 `admit=False` 且原因为 `too_short_or_empty`；长度达到 150 字符以上的实质复盘会话仍返回 `admit=True`

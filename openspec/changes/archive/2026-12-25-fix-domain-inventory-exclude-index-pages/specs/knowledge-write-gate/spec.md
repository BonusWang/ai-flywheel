# knowledge-write-gate Specification Delta

## MODIFIED Requirements

### Requirement: Schema 四域路由解析与领域页路由校验
当挂载 Wiki 启用门禁且 `.wiki-schema.md` 声明了 `content_contract.deposit_routing` 时，系统 SHALL 动态解析各领域的触发口径、目标分区路径模板与允许页面类型，并在路由候选发现时扫描候选项目对应子目录下的既有页面基名作为只读 `domain_inventory`（排除隐藏文件、归档目录，以及 frontmatter 显式声明的 `type` 不属于该领域允许 `page_types` 的非领域索引页，如 `project-config-index` 与 `project-knowledge-index`）。

系统 SHALL 对声明为项目领域页面类型（如 `project-algorithm`、`project-architecture`、`project-config`）的 `knowledge_doc` 计划项执行确定性路由与写前校验：
- 必须通过与经验卡同等的候选项目精确匹配与工作区/内容冲突校验；
- 目标相对路径必须落在该已验证项目对应领域的合法子目录下，并匹配 `.wiki-schema.md` 中声明的分区与 `path_pattern`；当目标路径的项目段使用该已验证项目的 `project_id` 或在候选集中唯一指向该项目的别名时，系统 MUST 将目标路径规范化为该项目的真实目录名路径，再执行既有页面读取、增量合并与写前校验；当路径项目段指向其他项目、未知项目或存在跨项目歧义别名时，MUST 拒绝路由（`domain_path_mismatch`），不得猜测或跨项目改判；
- 动作为 `update` 时目标文件必须已存在，且增量合并后必须保留原文件既有章节并在写前去除完全重复的内容（无新增实质内容时丢弃并留痕 `UPDATE_NO_NEW_CONTENT`）；增量预检所依据的小节模板 MUST 与写阶段合并取同一来源——目标页自身遵循的模板（由目标页 `type` 与 `knowledge_kind` 在领域模板中选定），MUST NOT 取领域内全部模板小节的并集；目标页无法确定模板时 MUST 拒绝路由（`increment_invalid`），不得回退并集或猜测；
- 动作为 `create` 而目标文件已存在时，MUST 不得静默覆写原文件（应改标或拒绝并留痕）。

#### Scenario: 领域目录中的索引页不进入 domain_inventory 且直接更新仍被拒收
- **WHEN** 候选项目 alpha 的配置目录同时存在 `database.md`（`type: project-config`）与 `配置索引.md`（`type: project-config-index`）
- **THEN** 路由候选发现得到的 `domain_inventory` 仅包含 `database`、不包含 `配置索引`
- **AND** 若计划仍直接以 `project-config` 路由更新 `配置索引.md`，路由校验 MUST 返回 `update_target_type_mismatch` 拒绝写入

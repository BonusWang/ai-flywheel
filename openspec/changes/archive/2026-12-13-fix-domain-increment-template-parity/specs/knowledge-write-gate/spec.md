# knowledge-write-gate Specification (Delta)

## MODIFIED Requirements

### Requirement: Schema 四域路由解析与领域页路由校验
当挂载 Wiki 启用门禁且 `.wiki-schema.md` 声明了 `content_contract.deposit_routing` 时，系统 SHALL 动态解析各领域的触发口径、目标分区路径模板与允许页面类型，并在路由候选发现时扫描候选项目对应子目录下的既有页面基名作为只读 `domain_inventory`（排除隐藏文件与归档目录）。

系统 SHALL 对声明为项目领域页面类型（如 `project-algorithm`、`project-architecture`、`project-config`）的 `knowledge_doc` 计划项执行确定性路由与写前校验：
- 必须通过与经验卡同等的候选项目精确匹配与工作区/内容冲突校验；
- 目标相对路径必须落在该已验证项目对应领域的合法子目录下，并匹配 `.wiki-schema.md` 中声明的分区与 `path_pattern`；当目标路径的项目段使用该已验证项目的 `project_id` 或在候选集中唯一指向该项目的别名时，系统 MUST 将目标路径规范化为该项目的真实目录名路径，再执行既有页面读取、增量合并与写前校验；当路径项目段指向其他项目、未知项目或存在跨项目歧义别名时，MUST 拒绝路由（`domain_path_mismatch`），不得猜测或跨项目改判；
- 动作为 `update` 时目标文件必须已存在，且增量合并后必须保留原文件既有章节并在写前去除完全重复的内容（无新增实质内容时丢弃并留痕 `UPDATE_NO_NEW_CONTENT`）；增量预检所依据的小节模板 MUST 与写阶段合并取同一来源——目标页自身遵循的模板（由目标页 `type` 与 `knowledge_kind` 在领域模板中选定），MUST NOT 取领域内全部模板小节的并集；目标页无法确定模板时 MUST 拒绝路由（`increment_invalid`），不得回退并集或猜测；
- 动作为 `create` 而目标文件已存在时，MUST 不得静默覆写原文件（应改标或拒绝并留痕）。

#### Scenario: 已有表结构页按增量更新通过校验
- **WHEN** 计划项声明路由至项目 alpha 的数据库结构页 `orders.md` 且 `action="update"`，原文件已存在且本次新增 1 个已证字段与 1 条坑
- **THEN** 路由校验与写前门禁通过，落盘后原文件已有字段完整保留且新字段已增量写入，并通过原子回读与 D2 后检

#### Scenario: 重复的增量内容被丢弃留痕
- **WHEN** 计划项对已有表结构页执行 `action="update"`，但其待补充条目均已存在于原文件中
- **THEN** 系统不修改磁盘文件，并记录 `UPDATE_NO_NEW_CONTENT`

#### Scenario: 领域页路径使用已验证项目的 project_id 或唯一别名时规范化落点
- **WHEN** 候选项目目录名为 `alpha-orders`、`project_id` 为 `alpha`，模型在 `wiki_route.project` 声明 `alpha` 且将 `relative_path` 写为 `{项目根}/alpha/数据库结构/orders.md`
- **THEN** 路由校验将其规范化为 `{项目根}/alpha-orders/数据库结构/orders.md`，读取该规范路径上的既有文件并完成校验与落点返回

#### Scenario: 领域页路径指向其他项目、未知段或歧义别名时仍被拒绝
- **WHEN** 模型声明项目 `alpha`，但 `relative_path` 的项目段为另一项目的标识、不存在的项目名或被多个候选项目共用的别名
- **THEN** 路由校验 MUST 拒绝该项（`domain_path_mismatch`），不得改写为目标项目目录

#### Scenario: 增量只属于目标页兄弟模板的小节时在路由阶段即被拒绝
- **WHEN** 领域 `业务算法` 同时声明算法页与口径页两个模板，目标页是一张 `knowledge_kind: algorithm` 的算法页，增量只含口径页模板独有的小节
- **THEN** 路由校验 MUST 拒绝该项（`increment_invalid`）并指明该小节，不修改磁盘文件；写阶段对同一增量给出同样的拒绝，P03 与 P04 判定一致

#### Scenario: 增量属于目标页自身模板的小节时通过路由预检
- **WHEN** 同一算法页收到属于算法页模板小节的增量
- **THEN** 路由校验通过并返回 `incremental=True`，路由阶段不修改磁盘文件

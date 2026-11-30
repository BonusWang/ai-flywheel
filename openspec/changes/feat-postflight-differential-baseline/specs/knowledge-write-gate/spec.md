# knowledge-write-gate Delta Specification

## MODIFIED Requirements

### Requirement: 写后钩子的中性配置名与遗留别名
`knowledge_sink` MUST 提供中性配置名 `postflight_hook_script`（环境变量 `FLYWHEEL_POSTFLIGHT_HOOK_SCRIPT`），用于声明契约根目录写入后的索引/校验钩子，使非 Wiki 的 Schema 治理知识库不必沿用 Wiki 术语。遗留配置名 `wiki_d2_postflight_script`（环境变量 `FLYWHEEL_WIKI_D2_POSTFLIGHT`）MUST 保持完全兼容。

系统 MUST 以「有效写后钩子」为唯一读取口径：取 `postflight_hook_script` 去除首尾空白后的值，为空时取 `wiki_d2_postflight_script` 去除首尾空白后的值。两者同时配置时中性名优先；空白值 MUST 视同未配置。

写前基线采集（开启差分后检时）、写后执行、回滚后的索引重同步、以及「要求脚本但未配置」的失败判定 MUST 全部读取该有效值：任一个配置名都能驱动同一个钩子，行为与只配置遗留名时完全一致。有效值为空且 `wiki_gate_require_scripts` 为真时，写后检查 MUST 仍以脚本缺失判定失败并回滚（错误码 `D2_SCRIPT_MISSING`）。

#### Scenario: 中性名优先
- **WHEN** `postflight_hook_script` 与 `wiki_d2_postflight_script` 同时配置了不同脚本
- **THEN** 有效写后钩子为 `postflight_hook_script` 的值

#### Scenario: 回落到遗留名
- **WHEN** 只配置了 `wiki_d2_postflight_script`
- **THEN** 有效写后钩子为该遗留值，写前基线采集与写后检查照常运行

#### Scenario: 环境变量配置中性名
- **WHEN** 设置 `FLYWHEEL_POSTFLIGHT_HOOK_SCRIPT` 而未在 `flywheel.yaml` 中配置任一名字
- **THEN** 加载后的 `postflight_hook_script` 为该环境变量的值，有效写后钩子取该值

#### Scenario: 两个名字都为空时失败关闭
- **WHEN** 契约根目录的写入需要写后钩子（`wiki_gate_require_scripts` 为真）而两个配置名都为空
- **THEN** 写后检查以 `D2_SCRIPT_MISSING` 失败并回滚本次写入

## ADDED Requirements

### Requirement: 差分后检的写前基线
`knowledge_sink` MUST 提供开关 `postflight_baseline`（默认假，环境变量 `FLYWHEEL_POSTFLIGHT_BASELINE`）。为假时写后钩子的调用方式与判定 MUST 与未引入该开关前完全一致。

为真且门禁适用时，系统 MUST 在本次文档事务的第一笔原子写入之前，以同一个有效写后钩子执行一次只读的写前采集：追加参数 `--phase pre`，不传 `--write-set` 与 `--baseline`。采集结果 MUST 以退出码 0 且含 `issues` 列表的 JSON 为准，并落盘到门禁证据目录（文件名以 `d2-pre-` 开头）；该文件路径即为本次写入的基线。

写后调用 MUST 追加 `--baseline <基线路径>`。写后钩子以退出码 0 结束而诊断 `status` 为 `WARN` 时，系统 MUST 把它视为通过，并在门禁结果的 `warnings` 中如实记录放行原因（含 `fail_reason`、存量 error 条数与问题码），证据中的 `postflight` MUST 记录 `baseline` 路径与完整诊断。

写前采集失败（非 0 退出、超时、无法启动，或输出不含 `issues` 列表）时，系统 MUST NOT 猜测或复用其他基线：记一条说明原因的门禁 warning，并以不带 `--baseline` 的写后调用回退到严格的全库判定。

#### Scenario: 开关关闭时契约不变
- **WHEN** `postflight_baseline` 为假
- **THEN** 写后钩子只在写后被调用一次，参数不含 `--phase` 与 `--baseline`

#### Scenario: 写前采集并作为写后基线
- **WHEN** `postflight_baseline` 为真且写前采集成功
- **THEN** 钩子先以 `--phase pre` 被调用一次，其 `--json-out` 文件路径原样作为写后调用的 `--baseline`，证据 `postflight.baseline` 记录该路径

#### Scenario: 存量债放行并上浮 warning
- **WHEN** 写后钩子退出码为 0 且诊断 `status` 为 `WARN`（仅存量债）
- **THEN** 文档保留、`verified` 为真，门禁 `warnings` 含说明存量条数与问题码的条目

#### Scenario: 写前采集失败回退严格判定
- **WHEN** 写前采集以非 0 结束或未输出 `issues` 列表
- **THEN** 系统记录「写前基线不可用」warning，写后调用不带 `--baseline`，判定与开关关闭时一致

#### Scenario: 环境变量打开开关
- **WHEN** 设置 `FLYWHEEL_POSTFLIGHT_BASELINE=1` 加载配置
- **THEN** `postflight_baseline` 为真；设为 `0` 时为假

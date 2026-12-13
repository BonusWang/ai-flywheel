# Tasks: Differential Postflight With a Pre-Write Baseline

- [x] 1. `config.py` 新增 `knowledge_sink.postflight_baseline`（默认 false）与 `FLYWHEEL_POSTFLIGHT_BASELINE` 环境变量映射；`flywheel.yaml.example` 同步说明 【test】
- [x] 2. `postflight.py` 新增 `run_preflight`（`--phase pre`，非 0 或无 `issues` 列表即视为无基线）；`run_postflight` 接受 `baseline` 并在 rc 0 且 `status: WARN` 时上浮 warning 【test】
- [x] 3. `gate.py` 暴露 `run_preflight`（关闭时返回 skipped）并把 `baseline` 透传给写后调用 【test】
- [x] 4. `knowledge.py` 在第一笔原子写入前取基线，写后传入；写前失败记 warning 并回退严格判定 【test】
- [x] 5. 新增 4 个测试：默认关闭只调一次且无 `--phase`；开启后 pre→post 基线路径一致且 WARN 上浮；写前失败回退无基线；env 开关生效 【test】
- [x] 6. `python scripts/verify_repo.py --frontend` 与 `openspec validate --all --strict` 通过 【test】
- [x] 7. 私有配置打开开关，重启 `flywheel serve`，触发一次真实沉淀批：确认 `d2-pre-*.json` 生成、写后诊断含 `baseline`、P04 `PASS` 【real】
   - 证据：`run-3e4e94956f`（2026-11-30 21:23 启动，飞书审批「同意并写入」后 21:44 执行）P04 `PASS`，P00–P07 全绿；7 篇知识文档的 `gate-20261130T1344…1348*.json` 均 `gate.postflight.status=pass` 且各带自己的 `d2-pre-20261130T134*.json` 基线；`registered_debt_channel=registry_missing` 如实上浮。

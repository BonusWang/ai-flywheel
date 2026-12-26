# 验证证据：fix-guard-empty-knowledge-root

> 证据分级：**test**（自动测试 / openspec / 仓库门禁）、**static**（代码与规范核对）、**real**（隔离沙箱里的真实进程，不是现役服务）。
> 本轮约束：不触碰现役配置、运行库与挂载知识库，不重启现役 `serve`，不触发真实批次。所有回放都在临时配置、临时 SQLite 库与临时根目录下进行；现役生效证据由维护者合入后补做。

## 1. 改动前基线（test：仓库门禁，HEAD `ffb080d`）

`python scripts/verify_repo.py`（未改前端，未加 `--frontend`）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 629 file(s) clean
[PASS] openspec: scanned: 19 | hits: 0
[PASS] pytest: 1839 passed in 466.76s (0:07:46)
OK: 4 check(s) passed.
```

运行前 import 核对：`ai_flywheel.__file__` 指向本 worktree 的 `backend/ai_flywheel/__init__.py`（环境变量 `PYTHONPATH=<worktree>/backend;<worktree>/tests`）。另在去掉 `PYTHONPATH` 后以 pytest 探针核对一次：pytest 自身通过 `tests/conftest.py` 仍解析到本 worktree 的 `backend`。

## 2. 修复前隔离回放（real：隔离沙箱，真实进程）

回放脚本在临时目录建独立 `flywheel.yaml`（`server.data_dir=./data`、`knowledge_sink.root=./kb`），两步各起一个新进程：

1. `seed`：写入 5 篇文档，建运行时并 `sync_fts_index()`；
2. `restart`：按给定形态清空根目录，再执行 `FlywheelRuntime.create(config_path=..., process_role="serve")`——与 `flywheel serve` 在 uvicorn 接管前执行的启动路径相同，启动同步在其构造函数里运行；stderr 单独捕获。

| 根目录形态 | 重启后 `knowledge_fts` 行数 | 空正文行数 | 抽样 `LENGTH(body)` | 检索 `replay-unique-token-3` | 重启 stderr |
|---|---|---|---|---|---|
| `rmtree`（根目录被整个删除） | 0 | 0 | — | 0 命中 | 空 |
| `clear`（根目录保留、内容清空） | 0 | 0 | — | 0 命中 | 空 |
| `zero`（5 个文件仍在、内容写为空，无 schema） | 5 | 5 | 0 | 0 命中 | 空 |

- 前两种即「知识根工作树被删、目录为空」的形态：既有 5 行索引被清空，检索失效，且没有任何日志。
- 第三种是任务边界之外的形态：候选文件数大于 0，宽松解析把空文件索引成空正文行，检索同样失效——与事故记录里「空内容记录 + 检索失效」的描述吻合；本次变更不改变这一形态（见 design.md Open Questions）。

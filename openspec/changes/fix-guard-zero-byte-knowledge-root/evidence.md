# 验证证据：fix-guard-zero-byte-knowledge-root

> 证据分级：**test**（自动测试 / openspec / 仓库门禁）、**static**（代码与规范核对）、**real**（隔离沙箱里的真实进程，不是现役服务）。
> 本轮约束：不触碰现役配置、运行库与挂载知识库，不重启现役 `serve`，不触发真实批次。所有回放都在仓库之外的临时目录里进行，各用一套临时配置、临时 SQLite 库与临时知识根目录；现役生效证据由维护者合入后补做。

## 1. 改动前基线（test：仓库门禁，HEAD `4933527`）

`python scripts/verify_repo.py`（未改前端，未加 `--frontend`），在改动前的干净工作树上运行（pytest 行末的 `(h:mm:ss)` 括注从略）：

```
[PASS] guardrails: 132 positive control(s) / root guard(s) held
[PASS] hygiene: 675 file(s) clean
[PASS] openspec: scanned: 21 | hits: 0
[PASS] pytest: 1851 passed in 531.31s
OK: 4 check(s) passed.
```

运行前 import 核对：`ai_flywheel.__file__` 指向本 worktree 的 `backend/ai_flywheel/__init__.py`（环境变量 `PYTHONPATH=<worktree>/backend;<worktree>/tests`）。pytest 探针：带 `PYTHONPATH` 与去掉它各跑一次，pytest 进程内的 `ai_flywheel.__file__` 均指向本 worktree（`tests/conftest.py` 自行插入本树的 `backend`），`tests/test_knowledge_index_empty_root_guard.py` 在改动前为 12 passed。

## 2. 修复前隔离回放（real：隔离沙箱，真实进程）

回放脚本在仓库之外的临时目录里建独立沙箱：自己的 `flywheel.yaml`（`server.data_dir=./data`、`knowledge_sink.root=./kb`，调度与飞书监听关闭）、自己的 SQLite 库与自己的知识根目录。每一步各起一个新进程，`PYTHONPATH` 指向被测代码树：

1. `seed`：写入 5 篇文档，执行 `FlywheelRuntime.create(config_path=..., process_role="serve")`，启动同步在其构造函数里运行；
2. `shape`：把候选文件全部截断为 0 字节（文件仍在）；
3. `restart`：再次执行 `FlywheelRuntime.create(config_path=..., process_role="serve")`——与 `flywheel serve` 在 uvicorn 接管前执行的启动路径相同；stderr 单独捕获；
4. `inspect`：以 `skip_fts_sync=True` 起一个不做同步的进程，读回表与检索结果。

| 根目录形态（改动前代码） | 重启后 `knowledge_fts` 行数 | 空正文行数 | `LENGTH(body)` | 检索 `replay-unique-token-3` | 重启 stderr |
|---|---|---|---|---|---|
| `zero`：5 个文件仍在、全部截断为 0 字节，无 schema | 5 | 5 | `[0, 0, 0, 0, 0]` | 0 命中 | 空 |
| `zero` + 挂了 schema：5 个页面全部截断为 0 字节 | 0 | 0 | `[]` | 0 命中 | 空 |

- 无 schema 时，候选文件数大于 0，现有防护不介入：宽松解析把每个 0 字节文件索引成一行空正文，检索失效，没有任何日志。
- 挂了 schema 时，这些页面全部解析失败，表被重建为 0 行，检索同样失效，没有任何日志。
- 每个沙箱用完即删除；现役服务、运行库与真实知识根目录未触碰。

## 实施与验收

- [x] 1. 清点三处前端文案与内置 `anti_laziness` 策略，建立 68 条前端基线清单（655 字）与策略基线（402 字），保存固定口径脚本与前后清单到 `evidence/`【test】
- [x] 2. 精简 `GovernancePage.tsx`、`PolicyYamlTab.tsx`、`PolicyPreviewPane.tsx` 的 68 条说明/状态/空态/错误/提示文案，前端总计 655 → 346 字，保持按钮文案、字段名、`policy_id`、结构键、aria（含窄屏下预览开关的「预览」对象）与交互行为不变【test】
- [x] 3. 精简内置 `profile/policies/anti_laziness.yaml` 的 `description` 与 7 条规则文案（402 → 343 字），保持版本、结构、tag、规则条数与 22 个触发词不变，并写语义映射表 `mapping.md`【test】
- [x] 4. 用真实内核函数核对公开默认策略 47 条触发/路由样例（22 正例、10 负例、15 边界）与注入预览文本：正例全部 execution、正负与边界变化 0 条，证据存 `evidence/routing_samples_public.json`【test】
- [x] 5. 运行相关后端测试、前端 GovernancePage 测试与构建，并运行 `scripts/verify_repo.py --frontend` 门禁【test】
- [x] 6. 复算公开默认页面总字数 1057 → 689（降 34.8%），在报告如实标注未达 50%；外部覆盖包最终版只精简文案、触发词未改（execution 32 / deep 24 与精简前完全相等，路由变化 0），按最终文件核对私有侧策略 923 → 799（降 13.4%）、实际生效页 1578 → 1145（降 27.4%），本变更未单独落盘私有侧报告【test】
- [x] 7. 迁到已下线 Skill 调用监控的 main，修正黄点文案为「待复核笔记」：页头副标题与待拍板黄点保留精简文案；main 侧钉住旧待拍板提示的用例随精简文案对齐，新增用例钉住黄点 `title` 与页面不含已退役的 Skill 检修提示（黄点 `title` 退回旧值时该用例失败）；清单与计数按合并后的实际文案重算【test】

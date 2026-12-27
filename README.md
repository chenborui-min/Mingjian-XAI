# 明鉴 XAI · V2 可解释 AI 决策支持系统

> 第 59 题课程设计 · **V2**：在 V1「预测 → 解释 → 条件对照 → 人工复核 → 证据导出」的证据链之上，条件对照升级为带**可达性证明 + 统计筛选**的 V2 自适应稳健搜索，并新增「V2 · 可达性与可靠性」面板与 V2 / C5 同条件比较。

**🌐 在线演示（只读）：https://chenborui-min.github.io/Mingjian-XAI/**

![preview](preview.png)

## V2 新增了什么（在线演示里就能看到）

- **「V2 · 可达性与可靠性」面板**（条件对照页）：对保存的 V2 计算结果展示——
  - **目标可达性**：在裁剪和逻辑校准之前的概率范围上用单调映射取端点（允许负斜率），直接判断目标是否可能达到。例：银行数据 seed 101 的校准保守下界约 4.696%，而目标至多 2%，可直接排除。
  - **统计筛选**：独立筛选流在 8 / 16 / 32 / 64 / 128 个累计样本处检查；Clopper–Pearson 单尾错误率 + 并集界给出每次搜索内的同时覆盖控制（置信水平至少 95%）。下界 ≥ 1−失效率 通过；上界低于要求则淘汰出后续抽样；通过者按距离优先。
  - **V2 / C5 对照表**：生成调用、秒、距离、压力有效率（保存的结果自带 baseline；本地完整版可现场选「V2 与 C5 同条件比较」重跑，两者各享一份预算）。
  - **图表**：分阶段统计界限（下界 / 上界 / 实测 + 最低有效率线）、修改距离与扰动通过率散点。
  - **状态标签**：certified / unreachable / constraint_infeasible / unknown / timeout / search_exhausted / insufficient_evidence 均有中文说明；未通过筛选的补位结果标注为「经验候选」。
- 页面直接写明边界：**硬约束通过仅说明字段合法**；经验候选不能当作现实干预建议；通过范围检查不等于存在可行解。

## V2 实验（已校验，摘要）

- **6 臂对比**：A0 基础束搜索、A1 原 C5、A2 加界限、A3 自适应无界限、A4 固定 128 次筛选、A5 自适应加界限；两数据集 × 5 seeds，每任务每 seed 500 条（D_test），随机执行顺序，生成上限 6000 次与 120 秒。
- **规模**：5,000 份配对记录、30,000 次尝试校验通过；首选候选 200 次独立压力审计（噪声为数值列尺度 0.005 倍，另测半倍/两倍/五倍）。
- **描述性发现**（来自 `source/README.md` 口径，未作独立确认）：A1→A5 信用首选压力加权覆盖 83.5084% → 90.6662%（含经验候选）；通过统计筛选 1632/2500；只计通过者的加权覆盖 65.0538%，低于固定筛选 A4 的约 67.52%；平均调用增加 838.84；双方成功配对的距离平均增加 0.1141；银行覆盖 +0.051 个百分点、每例平均少查 242.78 次，500 次目标不可达。
- **验收**：后端 84 项通过、浏览器 8 项通过、完整构建与只读构建均完成（本机 Windows；未复验 Linux）。
- **声明**：V1 报告的 9.926 个百分点不属于 V2。

## 在线演示 vs 本地完整版

| 能力 | 在线演示（只读） | 本地完整版 |
|---|---|---|
| 8 个工作页面 / 案例、解释、对照、实验、复核查看 | ✅ | ✅ |
| 「V2 · 可达性与可靠性」面板（已保存的 V2 结果） | ✅ | ✅ |
| 选择搜索方法（V2 / V2 与 C5 比较 / 仅可达性 / 经典 C5）并**重新生成** | ❌（提示只读） | ✅ |
| 新建案例、运行预测、生成解释、提交复核、导出 | ❌（提示只读） | ✅ |

在线版由**真实本地系统导出的只读快照**（`demo-data.json`，约 2.5 MB）驱动：全部预测、解释、反事实与实验结果均来自真实运行，仅做体积裁剪（删界面不用的字段、下采样曲线），**未伪造**。

本地完整版（V2 运行库和模型独立于 V1）：在项目根目录执行

```powershell
powershell -ExecutionPolicy Bypass -File .\v2\scripts\start.ps1
```

浏览器打开 http://127.0.0.1:8182 （账号见本地 `.runtime/credentials.json`，不随仓库分发）；停止用 `v2\scripts\stop.ps1`。

## 仓库结构

| 路径 | 内容 |
|---|---|
| `index.html`, `404.html`, `assets/`, `demo-data.json`, `demo-data/` | GitHub Pages 静态演示站点（V2 构建产物 + 真实数据快照） |
| `source/backend/` | FastAPI 后端（V2 算法、统计筛选、实验、任务）与测试 |
| `source/frontend/` | React + TypeScript 工作台源码（含 `reliability.tsx` V2 面板、`staticApi.ts` 只读数据层） |
| `source/scripts/` | 启动 / 停止 / 检查脚本、`export_static_demo.py` 只读快照导出 |
| `source/results/full/` | V2 正式实验摘要（means / by-seed / paired / verification / stress） |
| `source/protocol-v2.json` | V2 预注册实验协议 |
| `source/docs/` | V1 基线系统设计文档、工程验收、来源致谢、界面优化记录（2026-12-26） |
| `source/第59题_*.md` | 课程题目对应的完整设计方案与验证协议 |

历史版本：V1 站点与源码见 git tag **`v1`**（commit `cf2129b`）。

### 重新构建静态演示站点

```bash
cd source/frontend
npm ci
VITE_STATIC_DEMO=1 VITE_BASE=/Mingjian-XAI/ npm run build
```

需要 `source/frontend/public/demo-data.json`（已随仓库附带）；重新导出需先启动本地 V2 服务（8182），再执行：

```bash
MINGJIAN_API=http://127.0.0.1:8182/api/v1 ../.venv/Scripts/python.exe scripts/export_static_demo.py
```

## 技术栈

React 19 · TypeScript · Ant Design 5 · ECharts 5 · TanStack Query · Vite 6 ｜ FastAPI · SQLAlchemy · SQLite / PostgreSQL · Celery / Redis ｜ scikit-learn · XGBoost · SHAP · LIME · PyTorch（TabNet / FT-Transformer 复现变体）

## 数据来源与使用边界

- UCI Machine Learning Repository：*Default of Credit Card Clients*（CC BY 4.0，DOI 10.24432/C55S3H）、*Bank Marketing*（`bank-additional-full`）。
- 方法引用：SHAP（Lundberg & Lee, NeurIPS 2017）、LIME（Ribeiro et al., KDD 2016）、DiCE 等；详见 `source/docs/SOURCES_AND_ACKNOWLEDGEMENTS.md`。
- 本项目为**历史公开数据的课程研究项目**：预测结果不构成真实信贷或营销决策建议；反事实 / 条件对照仅说明模型对历史条件变化的响应，不代表可执行干预；注意力可视化不等于因果。
- 本仓库用于学习交流与课程展示。

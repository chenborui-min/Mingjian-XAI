# 明鉴 XAI · 可解释 AI 决策支持系统

> 第 59 题课程设计：把「预测 → 解释 → 条件对照 → 人工复核 → 证据导出」做成一条**可追溯、可复核、可复现**的决策证据链。

**🌐 在线演示（只读）：https://chenborui-min.github.io/Mingjian-XAI/**

![preview](preview.png)

## 在线演示能做什么

- **5 步演示路线**：选案例 → 看解释 → 条件对照 → 人工复核 → 导出证据；首页「一键载入演示案例」，首次进入有引导（可跳过）。
- **8 个工作页面**：决策分析工作台 / 数据中心 / 案例分析 / 条件对照 / 模型与解释 / 解释诊断 / 复核与回放 / 实验与导出，适配桌面、平板与手机宽度。
- **一句话读懂卡**：模型判为哪一类、概率与阈值差、3 个推高因素 + 2 个降低因素、解释质量状态。
- **只读说明**：GitHub Pages 是纯静态托管，演示版由**真实本地系统导出的只读快照**（`demo-data.json`，约 2.2 MB）驱动；所有预测、解释、反事实、实验成绩都来自课程项目的真实运行结果，**未伪造**。新建案例、运行预测、生成解释、提交复核、导出等写入操作会提示「公开演示版为只读」。

## 这个项目实际做了什么

- **数据**：两套 UCI 真实数据——Default of Credit Card Clients（30,000 条）与 Bank Marketing / bank-additional-full（41,188 条），严格分区（`D_fit → D_tune → D_cal → D_threshold → D_rank → D_gate → D_test`），封存测试冻结后才开放。
- **模型**：逻辑回归、浅层决策树、EBM、XGBoost、TabNet、FT-Transformer，两数据集 × 六类模型 × 五种子，共 60 个研究模型、72 个模型包。
- **解释**：模型无关 Permutation SHAP（覆盖预处理→模型→概率校准**整个管道**，校验概率空间加性）、树模型 TreeSHAP、LIME（独立邻域误差）、TabNet 真实逐步骤选择掩码、EBM 形状函数与真实树路径。
- **反事实**：约束感知条件对照——锁定字段、限制改动数与目标间隔，候选带距离、支持度、独立压力测试与硬约束校验。
- **质量评估**：重复 Top-5 一致性、SHAP 波动、LIME 邻域误差、注意力 vs SHAP vs 随机替换扰动对照；110 项预注册正式实验、17 张审核过的图、19 项工程验收全部通过（详见 `source/docs/ENGINEERING_STATUS.md`）。
- **诚实边界**：预注册的 4 条假设中只有 1 条成立（约束感知反事实在信用卡数据上的独立压力有效性加权覆盖 +9.9 个百分点），其余 3 条如实报告为未成立（详见 `source/README.md` 与 `source/docs/`）。

## 仓库结构

| 路径 | 内容 |
|---|---|
| `index.html`, `404.html`, `assets/`, `demo-data.json`, `demo-data/` | GitHub Pages 静态演示站点（构建产物 + 真实数据快照） |
| `source/backend/` | FastAPI 后端、模型、解释、反事实、任务与实验代码及测试 |
| `source/frontend/` | React + TypeScript 工作台源码（含 `staticApi.ts` 只读演示数据层） |
| `source/scripts/` | 启动/停止/检查脚本，`export_static_demo.py` 只读快照导出脚本 |
| `source/docs/` | 架构、部署、验收记录、来源与致谢 |
| `source/第59题_*.md` | 题目对应的完整设计方案与验证协议 |

### 重新构建静态演示站点

```bash
cd source/frontend
npm ci
VITE_STATIC_DEMO=1 VITE_BASE=/Mingjian-XAI/ npm run build
```

需要 `source/frontend/public/demo-data.json`（已随仓库附带）；重新导出需先启动本地完整服务，再运行 `source/scripts/export_static_demo.py`（见 `source/README.md`）。

### 本地运行完整版

见 [`source/README.md`](source/README.md)：`powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1` → http://127.0.0.1:8181 。

## 技术栈

React 19 · TypeScript · Ant Design 5 · ECharts 5 · TanStack Query · Vite 6 ｜ FastAPI · SQLAlchemy · SQLite / PostgreSQL · Celery / Redis ｜ scikit-learn · XGBoost · SHAP · LIME · PyTorch（TabNet / FT-Transformer 复现变体）

## 数据来源与使用边界

- UCI Machine Learning Repository：*Default of Credit Card Clients*（CC BY 4.0，DOI 10.24432/C55S3H）、*Bank Marketing*（`bank-additional-full`）。
- 第三方方法引用：SHAP（Lundberg & Lee, NeurIPS 2017）、LIME（Ribeiro et al., KDD 2016）、DiCE 等，详见 `source/docs/SOURCES_AND_ACKNOWLEDGEMENTS.md`。
- 本项目为**历史公开数据的课程研究项目**：预测结果不构成真实信贷或营销决策建议；反事实仅用于理解模型对历史条件变化的响应，不代表可执行干预；注意力可视化不等于因果。
- 本仓库用于学习交流与课程展示。

# 明鉴 XAI · 可解释 AI 决策支持系统

第 59 题课程设计的实际工程。采用真实 UCI 数据、六类实际训练模型、完整预测管道解释、约束反事实、可审计人工复核及可复现实验。前端八个工作页面全部连接后端，没有预置预测结果或伪造模型接口。

## 在当前电脑运行

环境已经安装在项目内，数据和模型已经生成。运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

打开 **http://127.0.0.1:8181**。首次初始化随机生成 `admin`、`analyst`、`auditor` 三个账户，密码在 `.runtime/credentials.json`，不提交到版本控制。API 文档在 `/docs`。

```powershell
# 查看本项目进程；停止只作用于登记的本项目进程
.\.venv\Scripts\python.exe .\scripts\manage.py status
powershell -ExecutionPolicy Bypass -File .\scripts\stop.ps1
```

本地运行模式为 SQLite WAL + 数据库持久任务 + 每任务独立 Python 子进程。任务离开页面后继续运行；取消会终止该任务的计算子进程。Linux 的 PostgreSQL / Redis / Celery 服务也已实际运行，并单独通过 72 项回归、72 个模型包一致性、五项浏览器流程及任务故障恢复验收。部署方式及验收网络范围见 [部署说明](docs/DEPLOYMENT.md)。

## 从空目录状态准备

需要 Python **3.12** 和 Node.js **22.12+**。所有库、虚拟环境、缓存、浏览器验证产物都保存在本项目；不要求全局安装 Python 库。

```powershell
# 安装锁定依赖并构建界面；初次下载可能较久
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
# 可选镜像参数：-IndexUrl https://pypi.tuna.tsinghua.edu.cn/simple

# 下载两套官方数据，实际训练六类模型；不会打开最终测试分区
.\.venv\Scripts\python.exe -m mingjian.cli bootstrap

# 启动后生成有明确来源的真实开发演示案例及解释
.\.venv\Scripts\python.exe .\scripts\seed_demo.py
```

`requirements-lock.txt` 记录 GPU 开发环境；`requirements-windows-cpu-lock.txt` 与 `requirements-linux-lock.txt` 分别锁定两个平台的 CPU 部署环境，并有独立的离线 wheel 缓存。全新 Windows CPU 环境和 Linux 容器已实际安装与验证。`frontend/package-lock.json` 锁定前端依赖；提供编译后界面时，运行服务不需要 Node.js。

## 推荐体验路径

1. **数据中心**：查看来源、字段、排除变量、重复分组、分区；可上传严格信用标准 CSV。
2. **案例分析**：从 D_gate 真实记录建立不可变案例，选择模型，生成冻结预测和 SHAP / LIME / 原生解释。
3. **条件对照**：锁定字段、限制变化数和目标间隔；比较候选的距离、支持度、独立压力测试和约束检查。可另存候选并重新预测。
4. **模型与解释**：对照六类模型、校准、PR、原生重要性；真实训练、发布和版本恢复。
5. **解释诊断**：检查重复 Top-5 一致性、SHAP 波动、独立 LIME 邻域误差、实际 TabNet 掩码。
6. **复核与回放**：核对快照、用原模型重新推理，追加带版本冲突检测的人工意见；已发布策略提供相对复核优先级。
7. **实验与导出**：实际运行解释、注意力、反事实及复核对照；查看图表、原始记录，下载带 SHA-256 清单的证据包。

“历史条件对照”用于理解过去输入的模型响应。数据不提供有证据的当前可执行干预变量，行动模式因此明确返回 `no_actionable_features`。经验压力测试比例不等于真实干预效果，也不是数学稳健性证明。

## 模型与数据协议

| 数据 | 真实记录 | 任务 | 主模型输入 |
|---|---:|---|---|
| UCI Default of Credit Card Clients | 30,000 | 下期违约 | 19 个原始字段；性别、教育、婚姻、年龄仅审计 |
| UCI Bank Marketing / bank-additional-full | 41,188 | 是否订阅 | 16 个原始字段；排除通话时长和三项审计属性 |

信用数据按完整原始特征重复组隔离；银行数据按官方行顺序进行时间留出，并隔离跨边界重复组。流程为 `D_fit → D_tune → fit+tune重拟合 → D_cal → D_threshold → D_rank → D_gate → D_test`。所有当前展示成绩都标注实际分区。

六类模型为逻辑回归、浅层决策树、EBM、XGBoost、TabNet、FT-Transformer。最后一种是明确标注的独立 ReGLU / pre-norm 复现变体，不冒称逐项复现原论文。深度模型后续训练使用 D_tune 选择的轮数进行固定轮数重拟合。

SHAP 主解释覆盖预处理、预测器及独立概率校准的整个管道，并检查概率空间加性。树模型另提供明确标为基础模型输出的 TreeSHAP。LIME 系数、拟合内分数、独立邻域误差分别保存。TabNet 展示真实前向计算选择掩码，并提供与 SHAP、随机顺序的替换扰动实验。

## 验证与实验

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1
# 已启动 API 与 worker 后，使用已有 Chrome / Edge 验证完整浏览器流程
Set-Location frontend
npm.cmd run test:e2e
```

浏览器测试使用 `.runtime/credentials.json`，创建带“浏览器验收”名称的真实 D_gate 案例。单元与集成检查使用独立临时数据库及明确标注的合成正确性夹具，绝不混入真实研究数据。

```powershell
# 用实际模型 UUID 替换 MODEL_ID，运行开发验证
.\.venv\Scripts\python.exe -m mingjian.cli experiment MODEL_ID --suite explanation --limit 12
.\.venv\Scripts\python.exe -m mingjian.cli experiment MODEL_ID --suite review --limit 10000
```

完整开发复核实验使用全部 D_rank / D_gate；小样本策略禁止发布。当前研究已完成两数据集、六类模型、五种子共 60 个研究模型训练，以及冻结后的全部 110 项正式实验；60 份预测汇总、四项预注册比较和 17 张已实际审核的图均已保存。确认性协议和后端继续冻结，不按最终测试结果改变模型选型。保留原始失败及不显著结果。

工程验证细节与当前边界见 [验收记录](docs/ENGINEERING_STATUS.md)；接口和状态约定见 [架构说明](docs/ARCHITECTURE.md)。用户已明确仅在当前电脑使用，不需要 ZIP 或传输交付；本机使用与校验入口见 [本机工程交接](docs/本机工程交接.md)，真实回执见 `deliverables/local-engineering-acceptance.json`。报告与 PPT 等用户校验工程后再制作。

## 目录

```text
backend/src/mingjian/  API、数据、模型、解释、反事实、任务、实验、证据
backend/tests/        隔离的算法正确性与工程集成检查
backend/migrations/   Alembic 初始关系模式
frontend/src/         React / TypeScript / Ant Design / ECharts 工作空间
frontend/e2e/         Playwright 实际浏览器验收
scripts/              本地安装、启动、停止、检查、真实案例准备
data/                 官方原始数据、版本化 Parquet 和分区清单
artifacts/            模型、实验、图表、协议、证据导出
.runtime/             数据库、凭据、日志、运行及验证记录
.cache/ .venv/        仅本项目使用的缓存与 Python 环境
```

数据与第三方方法的来源、软件归属和引用见 [来源说明](docs/SOURCES_AND_ACKNOWLEDGEMENTS.md)。课程评分由实际提交、演示和教师评审决定；工程实现不预设任何评分或论文录用结果。

# 工程架构与状态约定

## 请求与计算

```mermaid
flowchart LR
 UI["React 工作空间"] --> API["FastAPI / 会话 / CSRF / RBAC"]
 API --> DB["关系数据库：案例、快照、任务、Outbox、证据、审计"]
 DB --> Worker["原子领取任务 / 独立计算子进程"]
 Worker --> ML["冻结模型包 / SHAP / LIME / 原生解释 / 反事实"]
 ML --> Evidence["校验后的结果及 SHA-256"]
 Evidence --> DB
 Worker --> Artifacts["本地产物 / Parquet / JSON / PNG / SVG / ZIP"]
 UI --> Poll["任务轮询、取消、错误反馈"]
 Poll --> API
```

Windows 本地执行器从同一数据库领取任务；容器目标通过事务 Outbox 投递 Celery 队列。二者共享 `run_job` 状态机和产物格式。训练使用独立队列，交互任务不与训练共享 Celery 队列。没有在本地伪装 Redis 或 PostgreSQL。

## 关键约束

- **不可变输入与预测**：修改条件创建新案例；预测唯一键为 `(case_id, model_id)`。快照保存输入、完整模型指纹、概率、阈值、正类语义和管道轨迹。
- **解释绑定**：每份解释引用 prediction_id。缓存签名包括模型 / 输入 / 背景 / 参数 / 目标类别 / 策略 / 算法源码指纹；命中只复用版本一致的结果，另存当前预测的证据记录。
- **版本发布**：发布前检验文件哈希、概率范围、列顺序不变性、正类与清单一致性；事务切换 ActiveRelease。回滚创建新的发布引用，历史模型包保留。
- **复核策略**：绑定模型指纹、阈值、固定参考模型与诊断特征版本。全部开发训练 / 门控分区验证是发布前提。分数代表排序优先级，不作为校准错误概率。人工意见不写回真实标签。
- **幂等与并发**：任务唯一键 `(actor, kind, idempotency_key)`，不同请求体复用同键返回409；任务和 Outbox 同事务提交；任务领取使用条件更新。每次执行带独立 attempt_id，重复消息的监督进程不能终止或改写其他尝试。
- **取消与中断**： queued任务可直接取消；running任务由监督进程终止其拥有的子进程。心跳失效和异常退出保留 interrupted状态，不把未完成结果标为成功。重新创建任务会产生新的审计记录。
- **故障记录**：API 返回结构化错误和 X-Request-ID；计算错误保存在任务和滚动日志；算法无解搜索区分预算耗尽、超时、约束冲突，不宣称全局不可行。
- **模型包信任边界**：只加载项目内部训练、登记且通过哈希检查的 Joblib；不接受上传 Pickle。API 不提供任意文件路径或命令执行入口。

## 状态

| 对象 | 状态 / 转移 |
|---|---|
| 任务 | queued → running → succeeded / failed / cancelled / timeout / interrupted |
| 案例 | validated → ready / review_required → reviewed / needs_information / archived |
| 模型 | trained → validated → published；ActiveRelease决定当前默认模型 |
| 策略 | candidate → published；ActivePolicy按具体模型绑定 |

案例人工复核携带 expected_revision；过期版本返回409并保留已有记录。旧预测的解释完成后不能覆盖新预测的案例状态。

## API 分组

交互式完整契约由 `/docs` 与 `/openapi.json` 生成；请求 schema 对关键计算操作限制额外字段和参数范围。

| 分组 | 主要路径 | 权限 |
|---|---|---|
| 会话 | `/auth/login`, `/auth/session`, `/auth/logout` | 登录会话；写请求校验CSRF与来源 |
| 数据 | `/datasets`, `/{id}/profile`, `/{id}/records`, `/{id}/template`, `/datasets/imports` | 读取全部角色；登记仅admin |
| 模型 | `/models`, `/training`, `/{id}/validate`, `/{id}/publish`, `/model-releases` | 读取全部角色；训练与发布admin |
| 案例 | `/cases`, `/{id}`, `/predictions`, `/{id}/reviews`, `/{id}/trace`, `/{id}/replay` | analyst仅自己的案例；auditor只读 |
| 计算 | `/explanations`, `/counterfactuals`, `/jobs`, `/{id}/cancel` | analyst/admin写；任务所有权校验 |
| 研究 | `/experiments`, `/{id}/download`, `/policies`, `/{id}/publish` | 执行和发布admin；读取全部角色 |
| 证据 | `/exports`, `/{id}/download` | 案例读取权限；生成需写权限 |

## 反事实实现

在原始字段空间运行多起点束搜索，数值采用训练参考分位数 / MAD，类别采用合法字典编码。保留锁定属性、变化数、数值范围和业务类型限制。候选集合同时考虑距离、稀疏度、输入扰动筛选分数与参考支持距离。六个筛选扰动可用于选择；冻结候选后使用不同种子的20个扰动独立审计，审计结果不反馈选解。

强基线为近邻、DiCE random、DiCE genetic；另有束搜索、加支持度与完整方法消融。DiCE通过单调赔率映射对齐发布阈值，候选最终必须重新通过原模型、目标间隔与硬约束。生成调用和独立审计调用分别计数；各方法共用输入、预算和时间配置，保留失败记录。

## 可复现与研究边界

模型选择、校准、分类阈值、复核排序及门控分区分离。正式实验第一次打开测试时记录数据指纹、全部登记模型ID和源码指纹；后续修改超出冻结协议会被拒绝。信用数据自助法以案例为单位；银行数据采用连续行块，实际重采样策略与次数写入结果。

代码实现与开发验证不自动证明研究假设。没有显著差异时应如实报告；银行严格时间留出的表现较差也必须保留。参数搜索、五种子确认性实验、人工理解实验需要按协议单独实施和整理，不用界面演示替代。

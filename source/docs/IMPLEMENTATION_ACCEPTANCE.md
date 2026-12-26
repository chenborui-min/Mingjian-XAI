# 完整工程验收台账

本台账用于工程阶段；报告和答辩 PPT 等用户校验工程后再制作。既有 `ENGINEERING_STATUS.md` 的“本机通过”只代表其中列出的实际检查，不代表完整设计全部完成。

| 阶段 | 完成条件 | 当前状态 |
|---|---|---|
| 一、功能与实验实现补齐 | GPU 训练和 CPU 回放；独立版本反事实审计；数值范围编辑；正式研究编排、断点恢复、预算对照、分组和不确定性输出 | 当前版本 72 项后端检查、5 项 Windows 浏览器流程通过；新增 CSV 原文件归档、坏行定位及短名单候选筛选轨迹 |
| 二、目标环境与可靠性 | 真实 PostgreSQL、Redis、Celery；迁移、故障恢复、并发和性能；备份恢复 | Linux PostgreSQL 72 项回归、72 模型跨平台、5 项浏览器流程、prefork 四项故障检查及实际 Redis 停机恢复通过；性能与真实备份恢复通过。验收使用回环 host-network，生产 bridge 待目标机复验 |
| 三、开发研究与确认性评估 | 两数据集六模型五种子；开发阶段选择并冻结方法、模型和策略；封存测试只在冻结后开放；解释和反事实完整规模、消融、原始证据和区间 | 60/60 研究模型、10/10 完整开发策略、2/2 预算试验完成；协议与源码已冻结，110 项完整正式实验已启动，尚未全部完成 |
| 四、交付冻结 | 全检查重跑；全新本地环境恢复；离线运行材料、校验清单、演示数据、用户验收入口 | 全新 Windows CPU 环境离线安装、72 测试及 72 模型验证通过；Linux 离线镜像实际构建并运行。完整正式结果、17 图检查与离线交付总冻结仍待完成 |

## 2026-10-29 已保存的真实证据

- 注册表共有 72 个真实模型包：12 个初始开发模型及 60 个研究配置模型。研究模型不覆盖初始演示版本。
- `artifacts/studies/mingjian-2026-v1/training-state.json`：两数据集、六模型、五种子的训练配置、预重训 D_tune 选型成绩、模型 SHA256 和训练源码引用。
- 同目录 `development-state.json`、`development-execution.json`：10 份完整 D_rank/D_gate 复核策略、两组预算试验，执行失败列表为空。
- 信用任务按五种子平均选型 AP 选择 XGBoost，银行任务选择 TabNet；未按最终测试或最佳单种子选型。
- 两组反事实预算试验各 432 次尝试，包含六种方法与三个预算。银行试验未找到达标候选，所有方法的零成功结果均保留；这不能作为方法优越性证据。
- `.runtime/verification/postgres-linux-junit.xml`：Linux PostgreSQL 回归 72 项，无失败、错误或跳过；迁移幂等和 Alembic 结构检查通过。
- `.runtime/verification/playwright-results.json` 和 `container-browser/playwright-results.json`：Windows 与 Linux 服务各 5 项浏览器流程通过；各自保留截图和八页自动可访问性检查。
- `.runtime/verification/runtime-consistency.json`：当前源码全部 72 个模型包校验通过；同一案例离线、在线和复核队列的分数一致，旧版本重新推理一致。这份检查在正式测试开放前完成，封存字段是当时的历史状态。
- `.runtime/verification/celery-linux.json`、`container-broker-fault.json`：真实 Linux prefork 重复投递、运行中取消、worker 丢失、未领取消息补投，以及实际 Redis 停机后的持久投递恢复。
- `.runtime/verification/api-performance.json`：独立 Linux 服务的真实 HTTP 延迟、三种并发及未缓存解释耗时；每次预测核对参考概率。
- `.runtime/verification/backup-restore.json`：真实数据库和数据文件恢复到新位置，逐表 / 文件核对并回放七条原模型预测。
- `artifacts/studies/mingjian-2026-v1/frozen-protocol.json`：冻结源码 `96ee81337fa86ef8…`、数据、60 个模型、10 份策略、预算和统计规则；`final-state.json` 记录已经完成的正式运行，不能将后台启动视为全部完成。
- `.runtime/verification/portability-reference.json`：全部模型在当前环境中的 CPU 参考预测。独立环境的比较结果必须另行通过，不能把参考文件当作跨平台通过证明。

本台账是阶段快照，最终交付结论以重新采集的完整验收清单、正式研究产物及其校验值为准。

不将不显著的开发结果解释为已证明创新，不以简单预测准确率掩盖时间漂移，不将模拟版本审计解释为未来真实更新的保证。测试失败、搜索失败、解释失败均计入分母并保存原因。

本机硬件：RTX 4070 Laptop，8188 MiB，驱动 566.24；训练使用项目目录内环境。正式资源需求以实际计时和显存记录判断，必要时再生成供双 5090 服务器运行的可迁移包。

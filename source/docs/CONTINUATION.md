# 当前工程状态与继续入口

本文件用于中断后继续工程，不代表最终交付验收已经全部完成。实际数量以研究状态文件和 `ENGINEERING_STATUS.md` 为准；报告与 PPT 等用户校验工程后再制作。

**最终本机交接（2026-10-31）：用户已明确仅本机使用，不需要 ZIP，也不传输给别人。** 因此撤销打包与最终 ZIP 异地恢复条件。110 项正式实验、60 份预测汇总、四项预注册结论、17 图实际审核和严格 19/19 验收均已完成；刚实际复查本机健康接口、72 模型 / 六家族 / 两数据集、六个已验收界面资源哈希，以及两任务各一次原模型回放（误差均为 0）。按本机交付范围，工程已可交给用户校验，回执为 `deliverables/local-engineering-acceptance.json`，使用说明见 `docs/本机工程交接.md`。报告/PPT 仍待用户确认工程后制作。

发布恢复任务已按用户要求停止；任务计划程序停止后仍存活的四个发布 Python 进程也按 PID、创建时间、脚本及目录逐个核实后退出，证据 `.runtime/verification/local-delivery-scope-change/release-process-stop.json`。API 和 worker 保持运行。发布状态已标为 `cancelled_by_user_local_only_delivery`，原心跳已暂停并恢复正常通知策略。**不要按照下面的历史交接重新启动 ZIP 打包、发布恢复或模型训练。** 已有暂存负载和失败证据保留；最终 ZIP 恢复没有实际完成，不能宣称通过。

以下发布和实验恢复条目均为保留的历史过程，涉及 ZIP 的后续指令已由上述用户最新要求撤销。

**当前发布恢复入口（2026-10-31 UTC 11:43）：** `Mingjian-Final-Release-OneShot` 在 14400 秒上限真实退出 124，回执 `.runtime/verification/commands/1a17722dbe004c1d8ac35fd4e27f82ed.json` 保留。它已复制完整暂存负载并写出 `engineering_verified` 最终清单，311080 个清单文件、双平台、72 模型，清单 SHA256 为 `de7bd3366477a9a7240c3eab433acbedc435d00bff0bbc8c10f39e3d9a816b81`；尚无最终 ZIP。旧 PID 28508 已确认退出。**不要从零重复复制，也不要重启原研究。** 新无触发器普通用户任务 `Mingjian-Release-Recovery-OneShot` 已启动 `scripts/recover_release_delivery.py`，仅从该现有最终清单继续实际完整校验，不修改暂存负载。恢复脚本通过 12 项隔离安全测试，含预览拒绝、清单篡改、ZIP 路径穿越、大小写冲突、符号链接、全新目录与真实字节解压；证据 `.runtime/verification/release-delivery-recovery-junit.xml`。源码与正式预算均未修改。

查看 `.runtime/release-delivery-recovery.json` 的真实 PID / 创建时间、子进程及阶段；主日志 `.runtime/logs/release-delivery-recovery.log`，各步骤日志 `.runtime/logs/final-delivery-*.log`。任务持续完成：校验原最终负载 → 创建全新不可变 ZIP → 从该 ZIP 安全解压到独立全新目录 → 全量校验 → 全新离线安装 → 72 模型 / 12 预测回放 / 两解释 / ZIP 导出 → 最终严格 19 项验收 → 将绑定实际 ZIP 与 manifest SHA 的回执写到 `deliverables/final-delivery-receipt.json`。新恢复器有自身 SHA 防护，**运行期间不要修改脚本**。发生具体失败须保留证据处理，不能把旧 `incomplete_preview` 或尚未完成的阶段写成通过。完成后还须核实实际回执与步骤退出码、将所需外部恢复证据整理交付，并关闭心跳，再向用户集中交付；不制作报告/PPT。

**最新交接（2026-10-31 UTC 07:30）：** 110/110 正式运行及全量校验汇总已真实成功，汇总命令回执 `.runtime/verification/commands/6e34b172cb4c41d7be32040671f05e90.json`（退出码 0，6193.3 秒）；60 份预测汇总及四项预注册结论齐全。信用 H2 获得冻结端点支持，其他三项未确立，银行主要解释审计仍保留 4999 成功 / 1 失败。17 图均已生成并实际完成目检；F16 图例遮挡已修正复看，F09/F11 增加形状区分，F15 标注 98.75% 区间，新 PNG/SVG 哈希已绑定，旧九图哈希未变化。图廊现附完整说明和数据链接。

旧后处理仅在 `engineering-snapshot` 的 900 秒上限处真实超时（退出码 124），其前两步均退出 0；原记录完整保留，不重跑已成功的汇总或任何正式实验。**最终严格验收已由新的一次性普通用户任务 `Mingjian-Final-Verification-OneShot` 独立执行**，无触发器、不提权，时限 14400 秒，不带 `--allow-incomplete`。真实核验进程 PID 28848 / 创建时间 1793431712.5995047，状态证据 `.runtime/final-verification-processes.json`，原始日志 `.runtime/logs/final-strict-verification.log`。UTC 07:30 已确认持续读盘和独立祖先进程。后续先检查这个任务和实际进程，**不要因旧注意力恢复器的后处理失败而重启它或原正式研究**；`continue_engineering.py status` 的进程白名单不含此新验收命令，不能单凭其空列表判定没有活动。严格验收成功后继续最终双平台 ZIP、校验、独立新目录离线安装与迁移验收、外部不可变 ZIP 哈希回执。工程仍未宣布完成。

**2026-10-31 正式执行已完成，后处理进行中：** 原始执行器于 UTC 04:42:02 结束，100 项非注意力主实验完整保留，仅银行种子 43 的旧注意力诊断失败。独立恢复器已归档 18,779 个旧产物文件，并在统一 `AVX2,STRICT` 环境下实际完成全部十组注意力诊断；新 `final-execution.json` 于 UTC 05:10:29 记录 110/110、十个单元退出码均为 0、失败列表为空。恢复器目前调用真实汇总与后处理，旧原始监督器的 `failed` 状态属于已归档的已知故障，不能据此重启正式实验。最终清单合计 290,010 个文件，汇总正在逐个校验 SHA256；UTC 06:14 已核实汇总进程 PID 41456 / 创建时间 1793423440.3027976 持续读盘，尚不能把汇总或工程验收写成通过。

全量校验比早期局部数据量大。`finish_study.py` 的工程快照步骤超时已从 900 秒提高为 7200 秒；只调整非冻结工程脚本的检查时间上限，不改变方法预算或跳过任何校验。**当前正在运行的旧版后处理进程仍加载 900 秒值**，不应为了更新时间限制而打断其健康汇总。若之后仅工程快照发生真实超时，应保留超时记录，继续完成图表目检，然后用足够时限实际运行严格 `collect_verification.py`；无需重跑已成功的正式实验或已成功的汇总。恢复器在子进程运行期间不每 30 秒改写自身 `updated_at`，应按真实子进程 PID / 创建时间及 CPU / I/O 活动判断存活，不能仅凭该时间戳认定失败。

**2026-10-31 重启恢复记录：** 本机于北京时间 08:15:30 启动，重启前的监督器、执行器与服务均已退出，正式完成记录保留为 79/110。恢复前已将原状态和 SHA256 保存到 `.runtime/verification/restart-recovery/20261031T002143Z/`。核对既有三个一次性任务的路径、普通用户身份及无触发器定义后，先恢复服务和原研究，再恢复注意力数值恢复等待器，没有重复创建任务或重训模型。08:29 实测四个计算进程均消耗 CPU 并推进案例，本地健康接口返回 200；只有银行种子 43 的已知加性防护失败，统一注意力恢复器仍在等待主执行器结束。实际 PID、创建时间及案例进度见 `.runtime/verification/continuation-checks/20261031T002928Z.json`。这些是当时的恢复证据，后续仍须检查真实存活性。原始检查点保留每次方法调用的真实计时，未完成案例按原预算重新运行，不用检查点加载耗时替换方法耗时。

2026-10-30 用户进一步要求：持续完成全部正式实验与工程验收，到可以进入报告/PPT阶段时再集中汇报，不要求中途报进度。当前任务已配置每小时恢复检查的心跳 `automation`，实际计算仍由下述独立 Windows 任务持续执行。心跳应核实真实进程、处理失败，并在后处理结束后继续图表目检和最终离线交付；不能每次只读状态而永远不收尾。全部交付完成后暂停该心跳，并恢复正常通知策略。报告/PPT制作仍须等用户校验工程，不因后台心跳而提前开展。

用户再次明确允许 GPU 加速。神经网络训练已用 GPU；2026-10-30 已用实际 RTX 4070 跑完十六组 D_gate CPU/CUDA 完整链路对比，详见 `GPU_FEASIBILITY.md` 与 `.runtime/verification/inference-device-feasibility.json`。Transformer 大批量有收益，所测 TabNet 批量使用 GPU 反而更慢。按实测采用有收益的 GPU 路径，不能仅以“CPU一定慢”为由中途切换已冻结的正式计时对照。该可行性脚本没有修改模型文件或正式运行设备。

**数值故障恢复入口（2026-10-30 17:35 心跳发现）：** 银行种子 43 的注意力诊断在第 350 个索引处因 SHAP 加性防护失败而退出，其他正式实验仍正常执行。已只读复现并定位单条/批量 CPU 浮点差异，固定本机 Intel `MKL_CBWR=AVX2,STRICT` 可使该案例通过原有标准，不改后端与协议。已准备独立任务 `Mingjian-Attention-Recovery-OneShot`，由 `scripts/start_engineering_task.ps1 -AttentionRecovery` 启动：先等待原执行器真正结束且 100 项非注意力实验齐全，再归档并统一重跑全部十组注意力诊断，随后重新后处理。必须同时读 `.runtime/attention-numeric-recovery.json`，原监督器在原始任务结束后记录失败属于已知情况，**不要因此重复启动原始完整研究**。详见 `NUMERICAL_RUNTIME_RECOVERY.md`；原失败和修正范围必须在最终交付中保留和披露。

## 已冻结的研究

- 研究编号：`mingjian-2026-v1`。
- 后端源码 SHA256：`96ee81337fa86ef8bb48b9465824be0b640e18598b0a3c7e047b7970e83ae601`。
- 60 个研究模型已训练完成；加上初始开发模型，注册表为 72 个模型包。不要再次训练这 60 个研究版本。
- 当前源码的 10 份完整 D_rank/D_gate 策略及两组预算试验已完成。
- 完整协议、数据、模型、策略、方法预算和统计规则已经冻结；D_test 在冻结后开放。
- 正式实验共 110 项，运行时使用四个 CPU 进程、每进程固定四线程。2026-10-30 午睡后恢复时为 28/110；是否仍在运行须检查真实进程与近期案例日志，不可依据本文或旧日志判断。

**从正式协议冻结起，不得修改本研究使用的 `backend/src/mingjian/*.py` 或确认性协议。** 前端修复和证据图排版不改变冻结算法，但必须重新构建、验证界面资源，并更新相应验收记录。

```powershell
# 只读查看阶段与实际完成数量
.\.venv\Scripts\python.exe scripts/run_study.py status
# 查看正式执行及后处理状态
Get-Content artifacts/studies/mingjian-2026-v1/final-execution.json
Get-Content artifacts/studies/mingjian-2026-v1/postprocess-state.json
```

当前正式执行总日志在 `.runtime/logs/continued-formal_execution.log`；每个数据集 / 种子的逐案例进度在 `.runtime/logs/final-mingjian-2026-v1-*.log`。案例检查点及 SHA256 位于对应实验目录。旧 `confirmatory-full-study.log` 保留历史证据，不表示执行器仍存活。

当前由 `continue_engineering.py` 先等待正式执行器成功退出，再调用 `finish_study.py --watch` 汇总结果、生成完整 F01—F17 图、重新采集工程状态；后处理日志为 `.runtime/logs/continued-postprocessing.log`。它会明确停在“等待视觉检查与交付冻结”，不会伪造未检查图像的通过状态。

### Windows 长任务的实际归属

2026-10-30 已建立一次性、仅当前用户的任务 `Mingjian-Study-96ee8133-OneShot`，没有重复触发器、不保存密码、不使用提升权限的运行主体，也不弹出窗口。任务从 Windows 任务计划程序服务启动监督器，祖先进程为 `svchost.exe → services.exe → wininit.exe`，脱离 Codex 命令进程的生命周期；Python 虚拟环境自身的 Windows 作业对象仍存在，这是正常现象。监督器记录 PID、创建时间、真实步骤退出码、完成数量和心跳，不把启动成功视为交付完成。

```powershell
.\.venv\Scripts\python.exe scripts/continue_engineering.py status
Get-ScheduledTask -TaskName 'Mingjian-Study-96ee8133-OneShot'
Get-Content .runtime/engineering-continuation.json
```

状态文件仅为快照，必须同时查看 `live_project_processes` 和案例进度是否推进。监督器遇到非零退出码会停止并保留失败状态，不自动修改算法或缩减实验预算。原生任务不负责模型重训，也不自动批准图片检查或制作报告/PPT。

心跳检查记录保存在 `.runtime/verification/continuation-checks/`。2026-10-30 15:37 起的一次全量复核已实际校验当时完成的 32 项实验、74,112 个清单内文件，详情见 `20261030T073727Z.json`；完整扫描约八分钟，因为复核队列包含大量逐案例小文件。后续健康巡检应优先检查真实 PID/创建时间、心跳、近期日志和新增完成项，不必在无变化时反复全量读取同批文件。工程最终验收仍须对完整 110 项执行全部文件校验，不能把运行中的局部通过当作全部通过。

首次创建或在已核实旧任务退出、检查其定义并移除旧的本项目一次性任务之后，可运行 `scripts/start_engineering_task.ps1`。脚本会拒绝覆盖同名任务。普通命令沙箱中的后台子进程可能在会话退出后被清理，不能仅用 `Start-Process` 或 `Popen` 就声称任务会持续运行。

本地 API 与队列进程由另一个无触发器的普通用户任务 `Mingjian-Services-OneShot` 保持，入口是 `scripts/start_engineering_task.ps1 -Services`；它调用既有 `manage.py`，只管理带有本项目 PID / 创建时间记录的 API 与 worker。状态在 `.runtime/engineering-services.json`，日志在 `.runtime/logs/engineering-services.log`。该服务使用户能够查看本地界面，也供正式研究完成后的验收采集读取 OpenAPI。它不触发模型训练。

需要停止本项目任务时，可使用 Windows 任务计划程序停止上述确切任务名；停止服务也可用 `scripts/manage.py stop`，服务监督器发现受管进程退出后会结束。停止正式实验须随后从已签名检查点恢复，不可用操作系统挂起跨越计时实验的预算窗口。任务完成后可删除这两个同名任务定义；它们没有自动再次启动的触发器。不要操作其他任务或全局服务。

仅在确认监督器、执行器均已经退出、失败或机器重启后，才可手动恢复；**监督器存活时不要再启动以下命令**：

```powershell
.\.venv\Scripts\python.exe scripts/parallel_study.py --workers 4
# 后处理监控未运行时，再启动；文件锁会拒绝重复监控
.\.venv\Scripts\python.exe scripts/finish_study.py --watch
```

## 完整实验结束后的工程收尾

1. 核对 `final-state.json` 的 110 项完成记录、汇总结果和四项主假设登记；失败与不显著结果均保留。
2. 查看 `artifacts/evidence-figures/mingjian-2026-v1/gallery.html`，逐张检查新生成图；只有实际查看过图像后，才按当前 PNG / SVG 哈希更新 `visual-review.json`。目前前期九图已检查，正式研究八图尚待数据。
3. 用 `scripts/collect_verification.py` 严格核验全部项目；`--allow-incomplete` 只生成真实进度快照，不是通过入口。
4. 用 `scripts/build_release.py --platform both --archive` 创建最终离线包。此前的 `incomplete_preview` 仅用于迁移验收，不能改名冒充最终包。
5. 对最终包执行 `verify_release.py`，在新目录用 `restore_offline.py` 恢复，再用 `verify_relocation.py --root <恢复目录>` 检查。最终交付绑定实际文件 SHA256，不复制原用户数据库、会话、密码或私有备份。

## 已有环境证据

- Windows 当前后端与全新离线 CPU 环境：各 72 项回归；全新 CPU 环境 72 模型推理比较。
- Linux：实际 PostgreSQL 72 项回归、72 模型跨平台比较、prefork 四项故障检查、实际 Redis 停机后持久投递恢复。
- 实际数据库 / 数据文件恢复到新位置，七条历史预测原模型回放通过。
- 离线预览在独立目录安装后，72 模型校验、两任务六模型共 12 条预测及回放、两次真实解释和 ZIP 导出通过。
- 默认演示采用开发分区选出的信用 XGBoost / 银行 TabNet，固定代表种子 17；没有按最终测试挑选版本。
- 热模型单并发预测和案例读取目标已实测；并发更高时的延迟保留原始结果，不将单并发达标扩大为所有负载达标。
- Linux 验收是专用回环 host-network 配置，生产 bridge 网络仍需交付主机复验。详见 `DEPLOYMENT.md`。

本地服务：`http://127.0.0.1:8181`；隔离 Linux 服务：`http://localhost:8183`。两套凭据分别存于项目私有运行目录，不应放入公开材料。

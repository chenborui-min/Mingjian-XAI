# 本地与容器部署

## 当前已运行模式

Windows 本地虚拟环境、SQLite WAL、独立任务子进程及编译后的前端。在当前机器用 `scripts/start.ps1` / `scripts/stop.ps1` 管理。管理器通过 PID、进程创建时间、工作目录、命令身份检查后，才停止登记的项目进程及其子进程。

状态在 `.runtime/processes.json`，服务日志在 `.runtime/logs/`，默认仅监听回环地址8181。环境变量说明见 `.env.example`。开发时前端可另用 `npm run dev`，Vite代理到8181。

## PostgreSQL / Redis / Celery 目标部署

工程提供 `Dockerfile`、`Dockerfile.offline`、`compose.yaml`、Alembic 迁移和 CI 配置。当前已在项目专用 WSL Docker 28.5.2 / overlay2 引擎上实际运行 Linux 容器。数据库为 PostgreSQL 17.11，消息服务为 Redis 7，Celery 使用 Linux prefork；其回归、模型一致性、浏览器和故障恢复证据与 Windows 本地模式分别保存。Windows SQLite 文件不能直接作为 PostgreSQL 数据目录。

在具备 Docker 的机器准备 `.env`，填写随机 `POSTGRES_PASSWORD`，不要提交该文件。然后运行：

```powershell
docker compose config
docker compose build
docker compose up -d
docker compose ps
docker compose logs --tail 100 api dispatcher interactive-worker training-worker
docker compose exec api python -m mingjian.cli bootstrap
```

启动顺序为数据库健康 → migration完成 → API / dispatcher / workers。API监听本机8181，数据库与Redis不向宿主机发布端口。持久数据使用项目下的目录。Linux bind mount需先为 `.runtime/container`、`.cache/container`、`data`、`artifacts` 配置UID10001可写权限，禁止为解决权限问题直接对整个项目递归放开所有用户写权限。

本机验收使用 `compose.validation-host.yaml` 叠加配置，全部服务绑定 WSL 主机命名空间的独立回环端口：API 8183、PostgreSQL 55433、Redis 56380。它避免修改本机已有 Docker 的全局防火墙，且使用专用数据目录；基础生产 `compose.yaml` 的 bridge 网络仍需在实际交付主机验收，不能将本机 host-network 结果等同于 bridge 网络通过。

项目验收入口如下，依次执行；不要打印或复制验收环境文件中的随机密码：

```powershell
.\.venv\Scripts\python.exe scripts/container_runtime.py --driver overlay2 --setup --activate
.\.venv\Scripts\python.exe scripts/container_validation.py start
.\.venv\Scripts\python.exe scripts/container_validation.py registry
.\.venv\Scripts\python.exe scripts/container_validation.py seed
.\.venv\Scripts\python.exe scripts/container_validation.py verify
.\.venv\Scripts\python.exe scripts/container_validation.py broker-fault
.\.venv\Scripts\python.exe scripts/benchmark_api.py --restart-container-api
.\.venv\Scripts\python.exe scripts/verify_backup_restore.py
```

这组入口假定已加载离线基础镜像并构建 `mingjian-xai:verified`，以及已经生成 Windows CPU 参考预测；具体文件校验值在 `.runtime/verification/container-image-imports.json`、`portability-reference.json`。`registry` 只转移数据、模型、完成实验和策略，不转移用户、会话、案例或密码。`verify` 会新建独立 PostgreSQL 测试数据库和任务命名空间，不使用演示数据库运行 pytest。

跨平台验收既核对概率误差，也核对冻结阈值下的判断：float64 管道容差 1e-8，实际包含 float32 输出的管道容差为四个 float32 机器精度，神经模型为 5e-6。每个模型保存实际精度、最大误差和判断差异，不将微小的正常浮点舍入视为文件一致性失败。

CI 文件只是验证入口，不能代替已经执行的 CI 记录。最新实际状态见 `ENGINEERING_STATUS.md` 及其机器可读验收清单。

## 数据与迁移

`alembic upgrade head` 创建初始关系模式；重复执行应无副作用。初始迁移拒绝直接drop式回滚，以免清除证据。后续字段变动必须新增迁移，不能修改旧迁移来假装完成升级。

备份应成套保留数据库、data版本、artifacts、环境锁文件与源码版本；数据库和模型产物引用必须一致。模型/证据快照哈希用于完整性核对，不等于外部可信时间戳或不可篡改存证。

`verify_backup_restore.py` 实际执行 `pg_dump` / `pg_restore`，恢复到新的数据库和新的文件根目录，逐表计数、逐文件核对 SHA256，再登录恢复账户并对七条历史预测使用原模型回放。账户恢复文件与模型数据备份分别保存，备份不进入公开交付包。结果见 `.runtime/verification/backup-restore.json`。

## 离线目录恢复

`scripts/build_release.py` 只打包允许交付的源码、前端构建、真实数据和模型、完成实验、图表、验收文件与选定平台 wheel。它不复制原 `.venv`、数据库、用户、会话、密码、私有备份或 WSL 磁盘。默认要求其他工程验收已经通过；`--preview` 会明确生成 `incomplete_preview`，供研究尚未结束时检查迁移能力，不能作为最终交付。

解压后，准备对应平台的 Python 3.12，进入解压目录执行：

```powershell
python scripts/verify_release.py
python scripts/restore_offline.py
powershell -ExecutionPolicy Bypass -File scripts/start.ps1
# 启动后可从真实 D_gate 记录生成演示案例
.\.venv\Scripts\python.exe scripts/seed_demo.py
```

恢复器首先逐文件核对清单，再用包内 wheel 在当前目录创建 CPU 虚拟环境、执行 `pip check`、初始化迁移和全新随机账户，最后导入注册表并恢复模型发布引用；无需联网安装依赖或重新训练。已编译的前端随包提供，运行时无需 npm。原始构建、再次训练或浏览器测试仍需其各自工具，不宣称包中自带操作系统、Python 解释器或浏览器。

`scripts/verify_relocation.py` 使用恢复目录自己的解释器和代码，核对 72 个模型，实际生成两数据集六类模型的 12 条预测及原模型回放，再以真实计算子进程完成解释与 ZIP 导出；不会读取 D_test 作为演示输入。预览包通过迁移验收仅证明工程可恢复，完整正式实验及最终图表仍分别验收。

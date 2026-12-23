# CreativeLab

用于研究人智协作与数字创意的 Python 实验平台，包含受试者任务、研究后台、材料版本、分组、过程记录、盲评与分析导出。

## 本机运行

使用 Python 3.12。在克隆后的项目目录执行：

```bash
python deployment/bootstrap.py
python run.py --local-only
```

受试者入口：`http://127.0.0.1:8765/p/pilot/`；研究后台：`http://127.0.0.1:8766/research/`。首次运行生成独立的 `data` 和后台密钥；密钥从本机 `data/_system/researcher.key` 读取。实际生产站点的网址、邀请口令和密钥不在本仓库中。

默认材料在 `study/materials/default.json`。已运行站点的方案草稿和发布版本存储在数据库中，应在后台编辑。

## 代码结构

```text
run.py                  启动、参数、环境检查和数据目录锁
requirements.txt        固定版本的 Python 依赖
study/
  engine.py             实验状态机、分组与任务执行
  storage.py            SQLite、密钥和参与者文件镜像
  http.py               受试者/后台路由、登录和会话保护
  research.py           后台查询、盲评、评分与分析导出
  launch.py              HTTP 服务与公网状态
  images.py              图像生成插件接口
  tunnel.py              Cloudflare 隧道与 HTTPS 自检
  deploy.py              Windows 便携安装与原数据保护
  config.py              方案校验与材料配置
  catalog.py             阶段、实验版本和参与者编号规则
  access.py              一份个人邀请绑定一次参与，按邀请隔离会话
  recovery.py            研究人员恢复中断阶段，保留快照和干预日志
  flow.py                共用的流程规则、步骤依赖、条件路径及变更比较
  preview.py             独立调试数据、固定条件和真实流程的定向试跑
  participation.py       服务器暂停、存档退出及保留旧记录的自动重开
  errors.py              API 业务异常类型
  materials/default.json 初始化材料
  web/                   受试者与研究后台前端
deployment/
  manage.py              查看改动、阶段保存、GitHub 发布和代码部署
  version_policy.py      可公开路径及凭据检查
  server_release.py      服务器预检、备份、应用更新与代码回退
  bootstrap.py           Git 克隆后的依赖准备
  backup.py              含一致 SQLite 快照的私有整站备份
  server.example.json    不含真实主机/凭据的配置示例
  version-control.md     工作流、命令与恢复说明
  file_inventory.py      本机与服务器逐文件对照清单
  server_inventory.py    私有服务器文件与数据元数据扫描
tests/                   临时数据测试，不读取真实受试者记录
.githooks/               提交与推送前的私密信息检查
AGENTS.md                协作约定：阶段提交由项目所有者决定
```

## 版本与数据

日常修改、测试网站部署、Git 阶段提交分别执行。只有明确决定保留的阶段才创建提交；没有自动提交或自动部署。详见 [版本与同步说明](../deployment/version-control.md)。

维护工作通过协作对话中的 1–11 项指令执行，原 BAT 菜单已移除，底层命令行工具继续保留。

展示版本采用 `阶段.内容.功能`，电脑开发版本为 `0.1.2`。0 为预试、1 为正式；修改作答材料或流程后发布下一内容版本（如 `0.2.1`），功能补丁只改第三位。新内容版本的功能位从 1 开始；草稿不递增版本号，Git 提交独立管理。内容相同的功能补丁共用一批数据，保留 `data/batches/pilot/v0.1/` 这样的稳定目录和 `S0-V0001-P000001` 编号；补丁清单另存于批次 `releases/`，不会重写原方案或身份快照。

个人邀请只展示对应参与编号，实际访问使用长签名链接。通用邀请可供多个新浏览器首次参与，同一浏览器回到原记录；重复测试使用新的个人邀请。已报名邀请从待使用列表隐藏，继续链接位于参与者详情，不触发人工恢复。

受试者可点击暂停或按 ESC，服务器保存稿件并冻结剩余时间，界面模糊遮挡。继续实验、存档并退出保持原编号；预试从头开始须完整等待十秒，封存旧记录并自动领取新编号。正式阶段暂不开放自行重开。暂停、有效用时、人工恢复和重开关联可在数据中追溯。

`data/`、`private/`、`.runtime/`、`backups/`、`logs/`、根目录私有 `README.md`、机器配置、生成清单和二进制运行环境均不进入 Git。GitHub 保存可公开源代码；实验数据使用私有整站备份保存和迁移。

## 流程设计与定向预览

“方案与招募”包含流程总览、定向预览、流程编辑、材料设置、检查与发布五个区域。总览显示条件矩阵、同一意图下的两份 AI 工作稿、建议时机分支及实际步骤路径。

定向预览可固定主任务 G1–G4、早/晚建议、简报与意图，从指定步骤进入。使用实际 Study 引擎和受试者页面，前置作答自动补齐并标记为演示。草稿和已发布材料均可试跑；每个预览冻结创建时的方案，修改后新建预览核对。加速演示会标明缩短后的计时，图像服务不会真实调用。

流程编辑采用流程、实际页面、步骤属性三栏，支持步骤标题与说明、结束方式、按钮文案、区域与出现条件、参考稿顺序、直接/确认/经历史恢复，以及建议点击展开。当前支持既有步骤与时机分支内的顺序调整；原稿先于编辑、建议与构思先于终稿等依赖保留，新题型需扩展组件。发布检查列出与当前已发布方案的差异，阻止缺失步骤、相同的时机分支或恢复成本失去区别，并提示位置与说明文案可能引入的额外差异。

预览需后台登录，保存在独立 `data/_previews/<id>/` 数据库，使用 D- 编号，不消耗普通采集编号、随机分配序列或招募名额。调试记录可下载和续作，完整备份包含这些记录；普通采集导出和分析不混入预览。

## 验证

```bash
python tests/verify_flow.py
python tests/verify_deploy.py
python tests/verify_version_control.py
python tests/verify_catalog.py
python tests/verify_access.py
python tests/verify_participation.py
python tests/verify_flow_designer.py
python deployment/manage.py check
```

## 服务器

服务器使用 Ubuntu、Python 3.12、systemd 与 Cloudflare Tunnel。应用端口仅监听回环地址，后台通过 HTTPS 密钥登录。将配置示例复制为私有 `private/server.json`，填入自己控制的服务器及独立 SSH 密钥，保留并验证 SSH 主机指纹。服务器依赖及服务需先行配置。

本仓库不授予对任何现有生产站点、数据库或服务器的访问权限。

恢复按钮支持开始时、首次编辑保存后、延迟若干秒出现。条件由服务器校验；延迟只计算有效编辑时间，暂停期间不累计。出现条件未满足时受试者页面不提前显示恢复入口。按钮出现只更新控件，保留正在输入的稿件。

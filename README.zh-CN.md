# Moss Agent

**为组织而建的可信 AI 智能体平台。** 团队有人做了一个好用的工具，怎样让其他人也能用上同一个可靠版本？在 Moss FDE 约定它应该做什么，在 Moss Marketplace 发布经过审核的版本，同事再用自己的账号和权限，通过 Moss Agent 使用它。

[English](README.md) · [产品愿景](docs/VISION.md) · [组件许可](LICENSE.md)

## 安装三个应用

下载 [main 分支 ZIP](https://github.com/forturn-art/moss-community/archive/refs/heads/main.zip) 并解压，或直接克隆仓库。每个应用独立安装、独立保存数据，可以共用团队部署的一套 FDE 和一套市场。Agent 的命令从 `cd agent` 后开始，FDE 和市场的命令块从仓库根目录开始。

| 应用 | 安装入口 | 首次体验 |
| --- | --- | --- |
| Moss Agent | [Agent 安装说明](agent/README.md) | 自建管理员，登录工作台，跟随提示配置自己的模型。 |
| Moss FDE | [FDE 安装说明](moss-fde/README.md) | 初始化团队工作台，创建任务并写下验收标准。 |
| Moss Marketplace | [市场安装说明](marketplace/README.zh-CN.md) | 创建发布者和审核者，用两个账号提交并审查一个插件版本。 |

部署时自行选择站点地址、账号和数据目录。Agent 与 FDE 的模型连接由使用方填写和保管。市场的发布审核、FDE 的普通任务和文档统计示例都可以在没有模型连接时使用。

三端完整流程的受测环境为 Apple Silicon Mac。市场执行插件审核依赖 macOS 的 Seatbelt 隔离。Python、Node.js 版本和 HTTPS 配置见各应用安装说明；长期使用请选择可持久保存的私有数据目录。

## 跑通一个插件

1. 在 FDE 新建任务，写下验收标准“统计 `Moss` 应返回 4”。
2. 打开市场开发者指南，用配套示例生成文档统计插件包。用发布者账号提交版本，再用独立审核账号通过审核。
3. 给 Agent 配置自己的市场地址。管理员在插件治理入口导入市场已批准的工件，核对权限并确认、启用。用 `Moss` 调用计数，把返回值和版本填回原任务。

上传插件包时，Agent 会向已配置的市场核对审核状态、版本和摘要。若要从列表一键在线安装，市场的该版本还须带有对应 Agent 版本的隔离实测回执。运营者先用已审核的下载件完成实测，再通过版本检查、送审和异人复核发布带回执的版本。[市场操作说明](marketplace/README.zh-CN.md)

只想先看计数逻辑，可在仓库根目录用 Python 3.11 或更高版本运行 `python3 examples/document-count/demo.py "Moss"`，输出应为 `4`。真正用于安装的插件包从市场开发者指南获取。

## 许可与反馈

Agent、FDE 的自有应用代码使用 Moss 社区许可。中国大陆约定行业使用这些组件，须先取得书面授权，整个项目的插件都应走授权指定的市场。插件开发 SDK 使用 MIT；市场适配和公开示例使用 AGPL-3.0-or-later。第三方组件按随附许可使用。[许可说明](licensing/LICENSING.md) · [行业授权](licensing/INDUSTRY-AUTHORIZATION.md)

欢迎在[讨论区](https://github.com/forturn-art/moss-community/discussions)分享想接入的团队工具。遇到问题请在 [Issues](https://github.com/forturn-art/moss-community/issues) 写明应用、版本和复现步骤。安全问题走[私密报告渠道](SECURITY.md)。

维护者 ben huang。

# Moss Agent · 可信 AI 智能体平台

[English](README.md)

你们团队有没有这样一个小工具：大家都想用，但每次都得找写它的那位同事？我们做 Moss，就是想让一个团队做成的工具，其他团队也用得起来。开发者在 **Moss FDE** 写清需求、开发和验收，通过 **Moss Marketplace** 提交具体版本供审核，组织在 **Moss Agent** 决定启用哪一版、哪些人可以在工作台或对话里用。已有软件的厂商也可以从接入一个功能开始。

## 现在就能试

[下载源码 ZIP](https://github.com/forturn-art/moss-community/archive/refs/heads/main.zip)，解压后在目录里运行下面这行。需要 Python 3.11 或更新版本。

```sh
python3 examples/document-count/demo.py "你好 Moss"
```

你会看到 **7**，中间的空格也算一个字符。换成你自己的文本再试试。这个[文档统计插件](examples/document-count/README.md)无需注册、安装依赖或填写模型密钥。另一项公开代码是[市场安装状态客户端](components/install-state/README.md)，它能帮市场页面判断主站是否已经装过某个插件版本。

这两项代码按 AGPL-3.0-or-later 开源。Agent、FDE 和 Marketplace 三款应用的完整安装版正在准备，发行时会分别列明许可。

## 为什么要做组织记忆

比如两组人处理同一类工单，都因为缺一份附件被退过。我们希望第一组核实的规则和例外能留下来，第二组可以直接用经过验证的提醒工具。把组织经验一步步变成更多人能用的技能，是 Moss 接下来想做的事。

你最想把哪个团队工具交给更多同事用？[来聊聊你的场景](https://github.com/forturn-art/moss-community/discussions)。试跑遇到问题，也可以[在这里反馈](https://github.com/forturn-art/moss-community/issues)。

维护者：ben huang。

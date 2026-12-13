# Moss Plugin SDK

Build Python plugins for Moss Agent and test their public interfaces in Moss Marketplace. The SDK provides the host context, caller identity, configuration and service clients. Core interfaces use the Python standard library.

Requires Python 3.11 or later. Install the adjacent source with `python -m pip install .` or install the matching wheel provided by the Marketplace. Resource data types are available with `python -m pip install ".[resources]"`. Import `HostContext` from `dsh_plugin_sdk` to type the public plugin factory.

Source and wheel include the MIT License. The wheel contains only the SDK and its package metadata.

## 简体中文

本 SDK 为 Moss 插件提供调用身份、宿主上下文、配置和服务接口。从本目录执行 `python -m pip install .`，或安装同版本的市场发行包。插件的运行环境和模型由部署方配置。

# Document-count plugin

With Python 3.11 or newer, run `python3 demo.py "Moss"` from this directory. The result is `4`. The plugin counts Unicode code points, including spaces. Try an empty string or pass a phrase in your own language.

The market reference plugin exposes a factory, a lifecycle and an action named `count`. The example includes the real plugin manifest. For this standalone edition we replaced the SDK's type-only host-context import with a local structural type and added a command-line caller. The count and lifecycle implementations come from the Marketplace reference tool v1.0.0. No account, model key, SDK installation or network connection is needed to run the demo.

The code in this directory is distributed under AGPL-3.0-or-later. The complete corresponding source and license are included. This local demo exercises the plugin directly. The public installation walkthrough spanning all three apps is in preparation.

用 Python 3.11 或更新版本运行 `python3 demo.py "你好 Moss"`，结果是 `7`，中间的空格也计入。你可以在本机修改计数规则，再用自己的文本试一遍。

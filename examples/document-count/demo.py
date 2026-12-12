"""Run the Moss Marketplace example on text supplied at the command line."""

import argparse
from types import SimpleNamespace

from market_reference_tool import create_plugin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", help="Text to count, including spaces")
    args = parser.parse_args()
    plugin = create_plugin(SimpleNamespace(plugin_id="market-document-check"))
    plugin.start()
    try:
        result = plugin.invoke({"action": "count", "text": args.text})
        print(result["result"]["characters"])
    finally:
        plugin.stop()


if __name__ == "__main__":
    main()

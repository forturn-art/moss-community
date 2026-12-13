"""Stable independent namespace over the plugin's sole source directory."""
from pathlib import Path

__path__ = [str(Path(__file__).resolve().parent.parent / 'src')]

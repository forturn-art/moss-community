"""Stable public namespace; business modules have one source location."""
from pathlib import Path

__path__ = [str(Path(__file__).resolve().parent.parent / "src")]

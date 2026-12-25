"""Lightweight built-in local Web GUI for music-to-sheet (zero extra dependencies)."""

from .server import create_server, run_server

__all__ = ["create_server", "run_server"]

"""Local, multi-instance MCP/HTTP gateway.

The gateway exposes one independent instance per profile. Each instance owns
its own configuration file, its own session/token files and its own listening
port, so instances can never collide with one another at runtime.

The only entry point external tooling needs is :func:`gardaneh.cli.main`.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"

"""
Images on another computer, over SSH.

What the package offers is loaded when it is first asked for: the SSH library alone
takes as long as a window, and somebody without a server has no use for it.
"""

import importlib

_IN = {
    "SSHConnection": "ssh_manager",
    "SSHConnectionError": "ssh_manager",
    "RemoteFileCache": "file_cache",
    "ConnectionDialog": "connection_dialog",
    "RemoteFileBrowser": "remote_file_browser",
}

__all__ = list(_IN)


def __getattr__(name):
    if name not in _IN:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(f".{_IN[name]}", __name__), name)

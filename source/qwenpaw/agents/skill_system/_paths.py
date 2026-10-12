"""Canonical existing paths without AppContainer volume-name lookup."""

from __future__ import annotations

import os
from pathlib import Path


def resolve_existing_skill_path(path: Path) -> Path:
    """Resolve through file handles, keeping symlink and volume identity.

    Windows AppContainer may read a directory but cannot query its DOS
    volume name. Compare normalized NT names with the provisioned working
    root, then map the relative path back to that root's usable DOS path.
    Paths resolving outside this user root fail closed.
    """
    if os.name != "nt" or not os.environ.get("QWENPAW_RUNTIME_INTERNAL_TOKEN"):
        return path.resolve(strict=True)
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.GetFinalPathNameByHandleW.argtypes = [
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
    ]
    kernel32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    def normalized_nt_path(value: Path) -> Path:
        handle = kernel32.CreateFileW(str(value), 0, 7, None, 3, 0x02000000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = kernel32.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 2)
            if not size:
                raise ctypes.WinError(ctypes.get_last_error())
            if size >= len(buffer):
                raise ValueError("Resolved skill path is too long")
            return Path(buffer.value)
        finally:
            kernel32.CloseHandle(handle)

    working = Path(os.environ["QWENPAW_WORKING_DIR"]).absolute()
    target = normalized_nt_path(path)
    working_target = normalized_nt_path(working)
    if not target.is_relative_to(working_target):
        raise ValueError("Resolved skill path is outside the user working directory")
    return working / target.relative_to(working_target)

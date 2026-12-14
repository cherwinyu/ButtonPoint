"""Shared declaration-only support for importing Windows modules in tests.

POSIX ctypes lacks the Windows callback factory. Pure tests may declare callback
signatures, but mock every OS API they exercise. This does not supply WinDLL,
windll, an event loop, or any Windows implementation, and never changes Windows.
Initialize here so standalone tests and discovery have the same import order.
"""
import ctypes
import sys

if sys.platform != "win32" and not hasattr(ctypes, "WINFUNCTYPE"):
    ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE

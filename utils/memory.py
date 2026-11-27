"""執行期記憶體調優與堆積歸還工具。

提供：
1. `configure_low_memory_gc()`：調降 Python 分代垃圾回收（GC）門檻，加快中長期物件回收。
2. `trim_process_memory()`：主動執行垃圾回收，並於 Linux glibc 環境透過 `malloc_trim(0)`
   將閒置堆積記憶體歸還給作業系統，降低容器常駐記憶體（RSS）。
"""
from __future__ import annotations

import ctypes
import gc
import sys
import threading
from typing import Any, Callable, Optional, Tuple

DEFAULT_GC_THRESHOLDS: Tuple[int, int, int] = (700, 10, 5)

_libc_lock = threading.Lock()
_libc_loaded: bool = False
_libc_handle: Optional[Any] = None
_libc_malloc_trim: Optional[Callable[[int], int]] = None


def configure_low_memory_gc(
    gen0: int = DEFAULT_GC_THRESHOLDS[0],
    gen1: int = DEFAULT_GC_THRESHOLDS[1],
    gen2: int = DEFAULT_GC_THRESHOLDS[2],
) -> Tuple[int, int, int]:
    """設定較積極的 Python 分代垃圾回收門檻，減少暫時物件滯留堆積的時間。"""
    gc.set_threshold(int(gen0), int(gen1), int(gen2))
    return gc.get_threshold()


def _get_malloc_trim() -> Optional[Callable[[int], int]]:
    """於 Linux 平台安全載入並快取 glibc 的 `malloc_trim` 函式參考。"""
    global _libc_loaded, _libc_handle, _libc_malloc_trim
    if not sys.platform.startswith("linux"):
        return None
    if _libc_loaded:
        return _libc_malloc_trim

    with _libc_lock:
        if _libc_loaded:
            return _libc_malloc_trim
        _libc_loaded = True
        try:
            libc = ctypes.CDLL("libc.so.6")
            fn = getattr(libc, "malloc_trim", None)
            if callable(fn):
                try:
                    fn.argtypes = [ctypes.c_size_t]
                    fn.restype = ctypes.c_int
                except (AttributeError, TypeError):
                    pass
                _libc_handle = libc
                _libc_malloc_trim = fn
        except Exception:
            _libc_handle = None
            _libc_malloc_trim = None
        return _libc_malloc_trim


def trim_process_memory() -> bool:
    """執行完整垃圾回收，並在 Linux glibc 環境嘗試呼叫 `malloc_trim(0)` 歸還閒置堆積給作業系統。

    在 Windows、macOS 或非 glibc（如 musl）環境下會安全略過並回傳 `False`。
    """
    try:
        gc.collect()
    except Exception:
        pass

    if not sys.platform.startswith("linux"):
        return False

    malloc_trim = _get_malloc_trim()
    if malloc_trim is None:
        return False

    try:
        return bool(malloc_trim(0))
    except Exception:
        return False

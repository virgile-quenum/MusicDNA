"""memory.py : rendre la mémoire au système. Le plan gratuit plafonne à 0,5 Go."""

import ctypes
import gc

try:
    _trim = ctypes.CDLL("libc.so.6").malloc_trim
except (OSError, AttributeError):   # hors Linux glibc
    _trim = None


def release():
    gc.collect()
    if _trim:
        _trim(0)

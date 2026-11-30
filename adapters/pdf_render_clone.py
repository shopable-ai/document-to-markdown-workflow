"""Optionally copy generated page renders without duplicating data blocks."""
from __future__ import annotations

import ctypes
import errno
from functools import lru_cache
import os
from pathlib import Path
import stat
import sys


@lru_cache(maxsize=1)
def _clone_function():
    if sys.platform != "darwin":
        return None
    clone = getattr(ctypes.CDLL(None, use_errno=True), "fclonefileat", None)
    if clone is not None:
        clone.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32)
        clone.restype = ctypes.c_int
    return clone


def try_clone_render(source: Path, destination: Path) -> bool:
    """Clone a regular file exclusively; return False if unsupported."""
    clone = _clone_function()
    # Let callers apply their original copy behavior to symlinks.
    if clone is None or source.is_symlink():
        return False

    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"cannot clone a non-regular page render: {source}")
        parent_fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            if clone(fd, parent_fd, os.fsencode(destination.name), 0) == 0:
                return True
            error = ctypes.get_errno()
        finally:
            os.close(parent_fd)
    finally:
        os.close(fd)

    if error in {errno.ENOTSUP, errno.ENOSYS, errno.EXDEV}:
        return False
    raise OSError(error, os.strerror(error), destination)

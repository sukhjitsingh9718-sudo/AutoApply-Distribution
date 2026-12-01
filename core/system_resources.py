"""Resource readings used by the local CV worker and benchmarks."""

import ctypes
import os
import sys
import threading
from contextlib import contextmanager

_cpu_lock = threading.Lock()
_previous_cpu = None


def windows_memory_status():
    """Return physical memory readings in bytes when Windows can provide them."""
    if sys.platform != "win32":
        return None

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32),
            ("load", ctypes.c_uint32),
            ("total", ctypes.c_uint64),
            ("available", ctypes.c_uint64),
            ("page_total", ctypes.c_uint64),
            ("page_available", ctypes.c_uint64),
            ("virtual_total", ctypes.c_uint64),
            ("virtual_available", ctypes.c_uint64),
            ("extended", ctypes.c_uint64),
        ]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return status.load, status.available, status.total


def cpu_load():
    """Return a host CPU fraction from consecutive Windows counter readings."""
    global _previous_cpu
    if sys.platform != "win32":
        return min(1, os.getloadavg()[0] / (os.cpu_count() or 1)) if hasattr(os, "getloadavg") else None
    with _cpu_lock:
        idle, kernel, user = ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        counters = idle.value, kernel.value + user.value
        previous, _previous_cpu = _previous_cpu, counters
        if previous is None or counters[1] <= previous[1]:
            return None
        return max(0, min(1, 1 - (counters[0] - previous[0]) / (counters[1] - previous[1])))


def preparation_intensity(root):
    """Return 0 (defer), 1 (reduced), or 2 (normal) for background work."""
    import shutil

    memory = windows_memory_status()
    cpu = cpu_load()
    if shutil.disk_usage(root).free < 512 * 1024**2 or (memory and memory[1] < 1024**3) or (cpu is not None and cpu >= 0.9):
        return 0
    if (memory and memory[1] < 2 * 1024**3) or (cpu is not None and cpu >= 0.75):
        return 1
    return 2


@contextmanager
def profile_worker_lock(root, *, filename=".preparation-worker.lock", wait=False):
    """Coordinate the desktop worker and scheduled process. The OS releases it on exit."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / filename).open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            from msvcrt import LK_LOCK, LK_NBLCK, LK_UNLCK, locking

            def lock():
                locking(handle.fileno(), LK_LOCK if wait else LK_NBLCK, 1)

            def unlock():
                locking(handle.fileno(), LK_UNLCK, 1)
        else:
            from fcntl import LOCK_EX, LOCK_NB, LOCK_UN, flock

            def lock():
                flock(handle, LOCK_EX if wait else LOCK_EX | LOCK_NB)

            def unlock():
                flock(handle, LOCK_UN)
        try:
            lock()
        except (PermissionError, BlockingIOError):
            yield False
            return
        except OSError as exc:
            if os.name != "nt" or exc.errno != 13:
                raise
            yield False
            return
        try:
            yield True
        finally:
            handle.seek(0)
            unlock()

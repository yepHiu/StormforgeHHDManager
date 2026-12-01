"""Per-disk locks for privileged actions.

A long SMART pass must not hold a global lock that blocks eject/refresh of
*other* disks. Two SLEEP (or SLEEP + SMART) commands must never run on the
same disk at once.
"""
import threading
from contextlib import contextmanager


class DiskBusy(Exception):
    """The target disk already has a privileged action in progress."""


class DiskActionGate:
    def __init__(self):
        self._meta = threading.Lock()
        self._locks = {}
        self._reasons = {}

    def _lock_for(self, index):
        with self._meta:
            lock = self._locks.get(index)
            if lock is None:
                lock = threading.Lock()
                self._locks[index] = lock
            return lock

    def acquire(self, index, reason="action", timeout=None):
        if index is None:
            return False
        lock = self._lock_for(index)
        if timeout is None:
            ok = lock.acquire()
        else:
            ok = lock.acquire(timeout=timeout)
        if ok:
            with self._meta:
                self._reasons[index] = reason
        return ok

    def release(self, index):
        lock = self._lock_for(index)
        with self._meta:
            self._reasons.pop(index, None)
        try:
            lock.release()
        except RuntimeError:
            pass

    def holder(self, index):
        with self._meta:
            return self._reasons.get(index)

    @contextmanager
    def hold(self, index, reason="action", timeout=None, raise_busy=False):
        if not self.acquire(index, reason, timeout=timeout):
            if raise_busy:
                raise DiskBusy(f"disk {index} busy ({self.holder(index)})")
            yield False
            return
        try:
            yield True
        finally:
            self.release(index)

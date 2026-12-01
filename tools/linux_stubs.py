"""Minimal stubs so Windows-only modules can be imported on Linux test hosts.

These stubs never talk to hardware. Production Windows runs use the real
pywin32 / wmi / winreg modules, which already exist on those machines.
"""
import sys
import types
import ctypes
import subprocess


class WinError(OSError):
    """Mimic ctypes.WinError so getattr(exc, 'winerror') works in tests."""

    def __init__(self, code=None, descr=None):
        self.winerror = int(code) if code is not None else 0
        super().__init__(self.winerror, descr or ("[WinError %d]" % self.winerror))


class _StubWinFunc:
    def __init__(self, name="fn"):
        self.name = name
        self.argtypes = None
        self.restype = None

    def __call__(self, *args, **kwargs):
        # Offline tests assume an elevated session, as the real app does.
        if self.name == "IsUserAnAdmin":
            return 1
        return 0


class _StubWinDLL:
    def __init__(self, name=None, use_last_error=False, **kwargs):
        self._name = name
        self._cache = {}

    def __getattr__(self, name):
        fn = self._cache.get(name)
        if fn is None:
            fn = _StubWinFunc(name)
            self._cache[name] = fn
        return fn


def install():
    names = (
        "win32api", "win32con", "win32security", "win32evtlog",
        "win32event", "win32service", "win32serviceutil", "servicemanager",
        "pythoncom", "pywintypes", "wmi", "winreg",
    )
    for name in names:
        if name in sys.modules:
            continue
        sys.modules[name] = types.ModuleType(name)
    ev = sys.modules["win32evtlog"]
    ev.EVENTLOG_BACKWARDS_READ = 1
    ev.EVENTLOG_SEQUENTIAL_READ = 2
    ev.EVENTLOG_ERROR_TYPE = 1
    ev.EVENTLOG_WARNING_TYPE = 2
    ev.OpenEventLog = lambda *a, **k: None
    ev.ReadEventLog = lambda *a, **k: []
    ev.CloseEventLog = lambda *a, **k: None

    # ctypes Windows APIs used by eject/inventory backends.
    if not hasattr(ctypes, "windll"):
        class _Windll:
            def __getattr__(self, name):
                return _StubWinDLL(name)
        ctypes.windll = _Windll()  # type: ignore[attr-defined]
    if not hasattr(ctypes, "WinDLL"):
        ctypes.WinDLL = _StubWinDLL  # type: ignore[attr-defined]
    if not hasattr(ctypes, "WinError"):
        ctypes.WinError = WinError  # type: ignore[attr-defined]
    if not hasattr(ctypes, "get_last_error"):
        ctypes.get_last_error = lambda: 0  # type: ignore[attr-defined]
    if not hasattr(ctypes, "set_last_error"):
        ctypes.set_last_error = lambda code: None  # type: ignore[attr-defined]

    # subprocess flags used by production Windows paths.
    if not hasattr(subprocess, "STARTUPINFO"):
        class _STARTUPINFO:
            def __init__(self):
                self.dwFlags = 0
                self.wShowWindow = 0
        subprocess.STARTUPINFO = _STARTUPINFO  # type: ignore[attr-defined]
    if not hasattr(subprocess, "STARTF_USESHOWWINDOW"):
        subprocess.STARTF_USESHOWWINDOW = 1  # type: ignore[attr-defined]
    if not hasattr(subprocess, "CREATE_NO_WINDOW"):
        subprocess.CREATE_NO_WINDOW = 0x08000000  # type: ignore[attr-defined]
    if not hasattr(subprocess, "SW_HIDE"):
        subprocess.SW_HIDE = 0  # type: ignore[attr-defined]
    return True

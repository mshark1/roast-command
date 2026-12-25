"""Make a child program end when this one does, however this one ends (#274).

A parent that is stopped with ``terminate()`` on Windows (``TerminateProcess``) gets no chance to stop its own children, so
a child such as ``rtl_433`` can stay behind holding the USB receiver. On Windows the child is put in a job object that
kills everything in it when the last handle to the job closes, which the system does when the parent's process ends,
however it ends. On Linux the child asks for a signal when its parent ends. macOS has neither: a parent that is killed
without the chance to clean up (``kill -9``) leaves the child running, and a normal stop (SIGTERM, Ctrl-C) is handled by the
caller.
"""
from __future__ import annotations

import sys

_JOB = None          # the job handle, kept open for as long as this program runs
_KILL_ON_CLOSE = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
_EXTENDED_LIMIT_INFORMATION = 9  # JobObjectExtendedLimitInformation


def popen_kwargs() -> dict:
    """Extra ``subprocess.Popen`` arguments that tie the child to this process, where the system allows it at start."""
    if sys.platform.startswith("linux"):
        import ctypes
        import signal

        def die_with_parent() -> None:   # runs in the child, before it executes the program
            ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)   # PR_SET_PDEATHSIG
        return {"preexec_fn": die_with_parent}
    return {}


def tie_to_parent(proc, kernel32=None) -> bool:
    """On Windows, put ``proc`` in a job that kills it when this program ends. True if that was done; False elsewhere
    or if the system refused (the child then runs as before, untied). `kernel32`: for tests."""
    global _JOB
    if kernel32 is None:
        if sys.platform != "win32":
            return False
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("Read", "Write", "Other", "ReadBytes", "WriteBytes", "OtherBytes")]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("Basic", BasicLimits), ("Io", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    def sign(fn, restype, argtypes) -> None:   # a real WinDLL function takes these; a test's stand-in need not
        try:
            if restype is not None:
                fn.restype = restype
            fn.argtypes = argtypes
        except AttributeError:
            pass
    sign(kernel32.CreateJobObjectW, wintypes.HANDLE, [wintypes.LPVOID, wintypes.LPCWSTR])
    sign(kernel32.SetInformationJobObject, None, [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD])
    sign(kernel32.AssignProcessToJobObject, None, [wintypes.HANDLE, wintypes.HANDLE])
    if _JOB is None:
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return False
        info = ExtendedLimits()
        info.Basic.LimitFlags = _KILL_ON_CLOSE
        if not kernel32.SetInformationJobObject(job, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)):
            kernel32.CloseHandle(job)
            return False
        _JOB = job
    return bool(kernel32.AssignProcessToJobObject(_JOB, int(proc._handle)))   # noqa: SLF001 - the only way to the process handle

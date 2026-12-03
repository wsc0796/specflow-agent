"""Windows process-instance evidence for the synchronous in-process adapter."""

import ctypes
import hashlib
import os
from ctypes import wintypes
from functools import lru_cache


@lru_cache(maxsize=1)
def current_host_identity():
    """A local OS identity fingerprint; no hostname/PID guess across hosts."""
    if os.name != "nt":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
        if not isinstance(value, str) or not value:
            return None
        return "windows-host:" + hashlib.sha256(value.encode("utf-8")).hexdigest()
    except OSError:
        return None


def same_host_process_exited(instance):
    """Missing/foreign host identity is not evidence that shared I/O stopped."""
    local = current_host_identity()
    if not isinstance(instance, dict) or not local or instance.get("host_id") != local:
        return False
    return original_process_exited(instance)


def _kernel():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel


def current_process_identity():
    if os.name != "nt":
        # This build does not claim verified cross-restart process evidence on
        # another platform. Current-thread completion is still observable.
        return {
            "pid": os.getpid(),
            "creation_time": None,
            "platform": os.name,
            "host_id": current_host_identity(),
        }
    kernel = _kernel()
    handle = kernel.OpenProcess(0x1000 | 0x00100000, False, os.getpid())
    if not handle:
        raise RuntimeError("Cannot bind the review adapter to its Windows process instance")
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *[ctypes.byref(value) for value in times]):
            raise RuntimeError("Cannot read Windows process creation identity")
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return {
            "pid": os.getpid(),
            "creation_time": created,
            "platform": "nt",
            "host_id": current_host_identity(),
        }
    finally:
        kernel.CloseHandle(handle)


def original_process_exited(instance):
    if os.name != "nt" or instance.get("platform") != "nt" or not instance.get("creation_time"):
        return False
    kernel = _kernel()
    handle = kernel.OpenProcess(0x1000 | 0x00100000, False, instance["pid"])
    if not handle:
        return ctypes.get_last_error() == 87  # No such process; access denied is not proof.
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *[ctypes.byref(value) for value in times]):
            return False
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return created != instance["creation_time"] or kernel.WaitForSingleObject(handle, 0) == 0
    finally:
        kernel.CloseHandle(handle)

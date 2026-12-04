"""在用例边界交接绿区控制进程，后续用例仅在失败后检查卡占用。"""

import ctypes
from ctypes import wintypes
import json
import msvcrt
import os
import subprocess
import time

from selected_matrix import MATRIX, PIN, event, main


FIND_PROCESS = r"""
$ErrorActionPreference = 'Stop'
Get-CimInstance Win32_Process -Filter "Name LIKE 'python%.exe'" |
    Where-Object { $_.CommandLine -match '[/\\]urma_sgl[/\\]selected_matrix\.py' } |
    ForEach-Object {
        if ($_.CommandLine -match '[/\\]runs[/\\]urma-c8d2fc88-selected-96[/\\]1[/\\]') {
            $_.ProcessId
        } else {
            'unbound'
        }
    }
"""
GENERIC_READ = 0x80000000
FILE_SHARE_READ_WRITE = 3
OPEN_EXISTING = 3
PROCESS_TERMINATE_AND_SYNCHRONIZE = 0x100001
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateFileW.argtypes = (
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
    wintypes.DWORD, wintypes.HANDLE,
)
kernel.CreateFileW.restype = wintypes.HANDLE
kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel.WaitForSingleObject.restype = wintypes.DWORD


def read_bound_checkpoint(path, hosts):
    state = json.loads(path.read_text(encoding="utf-8"))
    if state["revision"] != PIN or state["hosts"] != hosts:
        raise RuntimeError("checkpoint_binding")
    return state


def original_pid():
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", FIND_PROCESS],
        capture_output=True, check=True, timeout=10, text=True,
    )
    lines = result.stdout.split()
    if "unbound" in lines or len(lines) > 1:
        raise RuntimeError("multiple_original_runners")
    return int(lines[0]) if lines else None


def guard_checkpoint(path):
    # 旧控制进程会先原子替换 checkpoint，再启动远端 rank。
    # Windows 文件共享模式在这个句柄关闭前拒绝替换，使得读取与停机之间无法启动新用例。
    handle = kernel.CreateFileW(str(path), GENERIC_READ, FILE_SHARE_READ_WRITE, None, OPEN_EXISTING, 0, None)
    if handle == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except OSError:
        kernel.CloseHandle(handle)
        raise
    return os.fdopen(fd, encoding="utf-8")


def handoff(path, hosts, deadline):
    while time.monotonic() + 210 < deadline:
        state = read_bound_checkpoint(path, hosts)
        if state.get("failure") or len(state["completed"]) == len(MATRIX):
            return state
        if state["pending"] is not None:
            if original_pid() is None:
                return read_bound_checkpoint(path, hosts)
            time.sleep(2)
            continue
        pid = original_pid()
        if pid is None:
            return read_bound_checkpoint(path, hosts)
        process = kernel.OpenProcess(PROCESS_TERMINATE_AND_SYNCHRONIZE, False, pid)
        if not process:
            if ctypes.get_last_error() == 87:
                continue
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if original_pid() != pid:
                continue
            with guard_checkpoint(path) as checkpoint:
                state = json.load(checkpoint)
                if state["revision"] != PIN or state["hosts"] != hosts:
                    raise RuntimeError("checkpoint_binding")
                if state["pending"] is not None:
                    continue
                if state.get("failure") or len(state["completed"]) == len(MATRIX):
                    return state
                if kernel.WaitForSingleObject(process, 0) != 0:
                    if not kernel.TerminateProcess(process, 73):
                        raise ctypes.WinError(ctypes.get_last_error())
                    if kernel.WaitForSingleObject(process, 5000) != 0:
                        raise RuntimeError("original_runner_exit_unconfirmed")
            event(stage="handoff", completed=len(state["completed"]), check_before_case=False)
            return state
        finally:
            kernel.CloseHandle(process)
    raise RuntimeError("handoff_deadline")


if __name__ == "__main__":
    try:
        raise SystemExit(main(handoff=handoff))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        raise SystemExit(f"selected_continue={reason}") from None

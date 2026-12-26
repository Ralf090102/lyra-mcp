"""A process that takes everything it started along when it is ended."""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _CREATE_SUSPENDED = 0x00000004
    _FLAGS = _CREATE_SUSPENDED | subprocess.CREATE_NO_WINDOW  # no console window, and no Ctrl+C from ours
    _PROCESS_ALL_ACCESS = 0x001FFFFF
    _EXTENDED_LIMITS = 9
    _MEMBER_IDS = 3
    _SYNCHRONIZE = 0x00100000
    _KILL_ON_JOB_CLOSE = 0x00002000
    _WAIT_TIMEOUT = 0x00000102

    class _BasicLimits(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class _Limits(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    class _Members(ctypes.Structure):
        _fields_ = (
            ("Assigned", wintypes.DWORD),
            ("Listed", wintypes.DWORD),
            ("Ids", ctypes.c_size_t * 512),
        )

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _kernel32.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)
    _ntdll.NtResumeProcess.restype = ctypes.c_long

    def _must(result: int | None) -> int:
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    def _new_job() -> int:
        """When its last handle goes, and so also when Lyra itself is killed, Windows ends all that is in it."""
        job = _must(_kernel32.CreateJobObjectW(None, None))
        limits = _Limits()
        limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
        _must(_kernel32.SetInformationJobObject(job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)))
        return job

    def _enter_job(job: int, pid: int) -> None:
        """Put a suspended process into the job, then let it run.

        A venv's `python.exe` starts the real interpreter as a child within milliseconds. Assigned after a normal
        start, that child would already be outside the job.
        """
        process = _must(_kernel32.OpenProcess(_PROCESS_ALL_ACCESS, False, pid))
        try:
            _must(_kernel32.AssignProcessToJobObject(job, process))
            if _ntdll.NtResumeProcess(process) != 0:
                raise OSError(f"process {pid} couldn't be resumed")
        finally:
            _kernel32.CloseHandle(process)

    def _look_at(pid: int) -> int:
        """A handle to wait on, or 0 if the process is gone already."""
        return _kernel32.OpenProcess(_SYNCHRONIZE, False, pid) or 0

    def _there(seen: int) -> bool:
        return bool(_kernel32.WaitForSingleObject(seen, 0) == _WAIT_TIMEOUT)

    def _look_away(seen: int) -> None:
        _kernel32.CloseHandle(seen)

    def _end_job(job: int, process: subprocess.Popen[bytes], deadline: float) -> None:
        """Waits for each member: a venv's `python.exe` is gone before the interpreter it started, and a job counts
        no processes any more a moment before they really are gone."""
        members = _Members()
        size = ctypes.sizeof(members)
        _kernel32.QueryInformationJobObject(job, _MEMBER_IDS, ctypes.byref(members), size, None)
        seen = [_look_at(pid) for pid in members.Ids[: members.Listed]]
        _kernel32.TerminateJobObject(job, 1)
        for handle in filter(None, seen):
            _kernel32.WaitForSingleObject(handle, max(0, int((deadline - time.monotonic()) * 1000)))
            _look_away(handle)
        _kernel32.CloseHandle(job)

    def _drop_job(job: int) -> None:
        _kernel32.CloseHandle(job)

    def _running(process: subprocess.Popen[bytes]) -> bool:
        return process.poll() is None

else:
    import signal

    _FLAGS = 0

    # The process leads a session of its own, which stands in for the job.
    def _new_job() -> int:
        return 0

    def _enter_job(job: int, pid: int) -> None:
        pass

    def _look_at(pid: int) -> int:
        return 0  # a venv's `python` becomes the interpreter, so there is no second process

    def _there(seen: int) -> bool:
        return True

    def _look_away(seen: int) -> None:
        pass

    def _end_job(job: int, process: subprocess.Popen[bytes], deadline: float) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
            while time.monotonic() < deadline:
                if process.poll() is not None:  # a dead process counts until it has been waited for
                    with contextlib.suppress(ChildProcessError):  # those it left are ours in a container, as pid 1
                        while os.waitpid(-process.pid, os.WNOHANG)[0]:
                            pass
                os.killpg(process.pid, 0)  # raises once the group is empty
                time.sleep(0.005)

    def _drop_job(job: int) -> None:
        pass

    def _running(process: subprocess.Popen[bytes]) -> bool:
        """Leaves a dead process unwaited-for: until then its id, which names the group, can't go to another."""
        if process.returncode is not None:
            return False
        try:
            return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None
        except ChildProcessError:
            return False


GONE_WITHIN_S = 5.0


class ProcessTree:
    """One started process. `end` acts on it and all that it started, and on nothing else."""

    def __init__(self, command: Sequence[str], cwd: Path, env: Mapping[str, str]) -> None:
        """Raises OSError if it can't be started."""
        self._first = threading.Lock()  # held for good by the first call of `end`
        self._over = threading.Event()
        self._looking = threading.Lock()
        self._interpreter = 0  # what `watch` looks at
        self._job = _new_job()
        try:
            self.process = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=_FLAGS,
                start_new_session=True,  # its own group to end; Windows ignores it
            )
        except BaseException:
            _drop_job(self._job)
            raise
        try:
            _enter_job(self._job, self.process.pid)
        except BaseException:
            self.process.kill()
            self.end()
            raise

    def watch(self, interpreter: int) -> None:
        """From now on the tree counts as running only while this process is there too.

        A venv's `python.exe` is there a few milliseconds longer than the interpreter it started.
        """
        with self._looking:
            if not self._over.is_set():
                self._interpreter = _look_at(interpreter)

    def running(self) -> bool:
        with self._looking:
            return _running(self.process) and (not self._interpreter or _there(self._interpreter))

    def ends(self, within: float) -> bool:
        """Whether it ends by itself in that time."""
        deadline = time.monotonic() + within
        while _running(self.process):
            if time.monotonic() > deadline:
                return False
            time.sleep(0.005)
        return True

    def end(self) -> None:
        """Ends the tree and returns once all of it is gone, or after GONE_WITHIN_S.

        Any thread may call it. Only the first does the ending: afterwards the ids may belong to other processes.
        """
        if not self._first.acquire(blocking=False):
            self._over.wait(GONE_WITHIN_S)
            return
        _end_job(self._job, self.process, time.monotonic() + GONE_WITHIN_S)
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.process.wait(1)
        with self._looking:
            self._over.set()
            if self._interpreter:
                _look_away(self._interpreter)
                self._interpreter = 0

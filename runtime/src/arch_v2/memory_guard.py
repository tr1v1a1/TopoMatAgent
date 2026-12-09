"""Local CPU evaluation safeguards. A resource stop has no scientific label."""

import ctypes
import os
import resource
import sys


class ResourceStop(BaseException):
    """Bypass official evaluators that catch Exception and return an invalid label."""


def memory_sample():
    sample = {"peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
    if sys.platform != "darwin":
        sample["peak_rss_bytes"] *= 1024
        return sample
    buf = ctypes.create_string_buffer(1024)
    if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage(os.getpid(), 2, buf) != 0:
        raise OSError("proc_pid_rusage")
    words = (ctypes.c_uint64 * 126).from_buffer(buf, 16)
    sample.update(rss_bytes=words[6], footprint_bytes=words[7])
    return sample


def process_sizes(pid):
    """Sample resident, footprint and virtual size (bytes) on the target Mac."""
    if sys.platform != "darwin":
        raise RuntimeError("This memory supervisor is validated only on macOS")
    buf = ctypes.create_string_buffer(1024)
    if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage(pid, 2, buf) != 0:
        raise ProcessLookupError(pid)
    words = (ctypes.c_uint64 * 126).from_buffer(buf, 16)
    # Avoid a subprocess for every poll. proc_taskinfo has two initial uint64s.
    task = ctypes.create_string_buffer(128)
    n = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo(pid, 4, 0, task, len(task))
    if n < 16:
        raise ProcessLookupError(pid)
    return dict(
        resident=words[6],
        footprint=words[7],
        virtual=ctypes.c_uint64.from_buffer(task).value,
    )

"""Ordered dispatch to persistent, independently supervised CPU workers."""

import os
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from uuid import uuid4

from .assets import read, save
from .campaign_state import append
from .memory_guard import process_sizes


def resident(pid):
    if sys.platform == "darwin":
        m = process_sizes(pid)
        return max(m["resident"], m["footprint"])
    try:
        lines = Path(f"/proc/{pid}/status").read_text().splitlines()
    except FileNotFoundError as exc:
        raise ProcessLookupError(pid) from exc
    return (
        int(next(line.split()[1] for line in lines if line.startswith("VmRSS:"))) * 1024
    )


class PersistentPhysicsPool:
    def __init__(self, run, reference, policy, workers=4, rotate=120):
        self.root = Path(run) / "physics_pool" / uuid4().hex
        self.root.mkdir(parents=True)
        self.reference = Path(reference)
        self.policy = policy
        self.workers = workers
        self.rotate = rotate
        self.command = [sys.executable, "-B", "-m", "arch_v2.stage_a.runner", "worker"]
        self.slots = {}
        self.serial = 0
        self.started = 0

    def launch(self, i):
        self.started += 1
        folder = self.root / f"worker_{self.started:04d}"
        folder.mkdir()
        env = dict(
            os.environ,
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            VECLIB_MAXIMUM_THREADS="1",
            PYTHONDONTWRITEBYTECODE="1",
        )
        for k in ("API_KEY", "CRYSTAL_API_KEY", "EXTERNAL_LLM_API_KEY"):
            env.pop(k, None)
        with (folder / "worker.log").open("wb") as log:
            proc = subprocess.Popen(
                [*self.command, str(folder), str(self.reference)],
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
                env=env,
                close_fds=True,
            )
        self.slots[i] = dict(
            proc=proc, dir=folder, born=time.monotonic(), count=0, job=None
        )
        self.event(i, "started", pid=proc.pid)

    def event(self, i, action, **data):
        append(
            self.root / "events.jsonl",
            dict(slot=i, event=action, time=time.time(), **data),
        )

    def stop(self, i, reason):
        w = self.slots.pop(i)
        p = w["proc"]
        if p.poll() is None:
            if reason in ("closed", "rotation"):
                p.stdin.close()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
            else:
                p.kill()
        p.wait()
        if not p.stdin.closed:
            p.stdin.close()
        self.event(
            i, reason, pid=p.pid, returncode=p.returncode, formal_tasks=w["count"]
        )

    def __enter__(self):
        try:
            for i in range(self.workers):
                self.launch(i)
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        for i in list(self.slots):
            self.stop(i, "closed")

    def __exit__(self, *args):
        self.close()

    def map(self, kind, values):
        pending = deque((i, 0) for i in range(len(values)))
        result = [None] * len(values)
        remaining = len(values)
        while remaining:
            for i in range(self.workers):
                w = self.slots[i]
                p = w["proc"]
                job = w["job"]
                if job:
                    index, retry, dir_, start = job
                    done = dir_ / "reply.json"
                    if done.exists():
                        reply = read(done)
                        if reply.get("job") != dir_.name:
                            raise ValueError("Physics result belongs to another task")
                        if "fatal" in reply:
                            raise RuntimeError(
                                f"Scientific worker contract failed: {reply['fatal']} ({dir_})"
                            )
                        if reply.get("infrastructure_fault"):
                            reason = "infrastructure_fault"
                        else:
                            result[index] = reply["value"]
                            remaining -= 1
                            w["job"] = None
                            w["count"] += kind == "candidate"
                            if w["count"] >= self.rotate:
                                self.stop(i, "rotation")
                                self.launch(i)
                            continue
                    else:
                        reason = None
                        try:
                            if resident(p.pid) > self.policy["hard_bytes"]:
                                reason = "memory"
                        except ProcessLookupError:
                            pass
                        if p.poll() is not None:
                            reason = "worker_crash"
                        if time.monotonic() - start > self.policy["wall_s"]:
                            reason = "wall"
                        if reason is None:
                            continue
                    self.event(
                        i,
                        "task_failure",
                        task=kind,
                        index=index,
                        try_index=retry,
                        reason=reason,
                    )
                    self.stop(i, reason)
                    self.launch(i)
                    if retry == 0 and reason in (
                        "worker_crash",
                        "infrastructure_fault",
                    ):
                        pending.appendleft((index, 1))
                    else:
                        result[index] = dict(failure=reason, attempts=retry + 1)
                        remaining -= 1
                elif pending:
                    if not (w["dir"] / "ready.json").exists():
                        if p.poll() is not None or time.monotonic() - w["born"] > 180:
                            raise RuntimeError(
                                f"Physics worker failed to initialize ({w['dir']})"
                            )
                        continue
                    index, retry = pending.popleft()
                    self.serial += 1
                    task = self.root / f"job_{self.serial:06d}"
                    task.mkdir()
                    save(
                        task / "request.json",
                        dict(kind=kind, value=values[index], retry=retry),
                    )
                    w["job"] = (index, retry, task, time.monotonic())
                    try:
                        p.stdin.write(str(task) + "\n")
                        p.stdin.flush()
                    except BrokenPipeError:
                        pass
            if remaining:
                time.sleep(0.025)
        return result

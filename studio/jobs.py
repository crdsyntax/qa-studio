"""Cola de ejecucion: un solo trabajo activo y bitacora incremental por trabajo."""

from __future__ import annotations

import collections
import json
import os
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio import catalog
from studio.config import StudioConfig

BATCH_RE = re.compile(r"^\[(?P<index>\d+)/(?P<total>\d+)\] batch (?P<module>\S+) \((?P<count>\d+) casos\)$")
CASE_START_RE = re.compile(r"^\[(?P<index>\d+)/(?P<total>\d+)\] (?P<id>[A-Za-z0-9][A-Za-z0-9._-]{0,39}) — ")
OUTCOME_RE = re.compile(
    r"^\s+(?:(?P<id>[A-Za-z0-9][A-Za-z0-9._-]{0,39})\s+)?"
    r"(?P<status>pass|pass_flaky|fail|error_infra|not_implemented|quarantined)\s+\((?P<duration>[\d.]+)s\)$"
)
DRY_CASE_RE = re.compile(r"^case (?P<id>\S+) (?P<module>\S+) (?P<flow>\S+)$")
QUARANTINE_RE = re.compile(r"^quarantined (?P<id>\S+)(?:\s+(?P<reason>.*))?$")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clock() -> float:
    return time.time()


@dataclass
class Job:
    id: str
    project_id: str
    config_path: Path
    workdir: Path
    argv: list[str]
    display: list[str]
    out_rel: str
    output_root: Path
    state: str = "queued"
    target: str = ""
    platform: str = ""
    created_at: str = field(default_factory=_now)
    created_clock: float = field(default_factory=_clock)
    started_at: str = ""
    finished_at: str = ""
    exit_code: int | None = None
    error: str = ""
    run_id: str = ""
    run_name: str = ""
    summary: dict[str, Any] | None = None
    cases: list[dict[str, Any]] = field(default_factory=list)
    log: collections.deque = field(default_factory=lambda: collections.deque(maxlen=4000))
    log_seq: int = 0
    last_case: str = ""


class JobManager:
    """Un hilo trabajador: una corrida a la vez por dispositivo."""

    def __init__(self, config: StudioConfig) -> None:
        self.config = config
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._process: subprocess.Popen | None = None
        self._worker = threading.Thread(target=self._loop, name="qa-studio-jobs", daemon=True)
        self._worker.start()

    def submit(
        self,
        job_id: str,
        project_id: str,
        config_path: Path,
        workdir: Path,
        argv: list[str],
        display: list[str],
        out_rel: str,
        output_root: Path,
        seed_cases: list[dict[str, Any]] | None = None,
        target: str = "",
        platform: str = "",
    ) -> dict[str, Any]:
        job = Job(
            id=job_id,
            project_id=project_id,
            config_path=config_path,
            workdir=workdir,
            argv=argv,
            display=display,
            out_rel=out_rel,
            output_root=output_root,
            cases=list(seed_cases or []),
            target=target,
            platform=platform,
        )
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            job.log = collections.deque(job.log, maxlen=self.config.max_log_lines)
            self._trim()
            self._queue.put(job.id)
        return self.snapshot(job.id) or {}

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self, project_id: str = "") -> list[dict[str, Any]]:
        with self._lock:
            jobs = [self._jobs[job_id] for job_id in self._order if job_id in self._jobs]
            if project_id:
                jobs = [job for job in jobs if job.project_id == project_id]
            jobs.sort(key=lambda job: job.created_clock, reverse=True)
            return [{**self._summary(job), "position": self._position(job)} for job in jobs]

    def snapshot(self, job_id: str, since: int = 0) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            lines = [entry for entry in job.log if entry["seq"] > since]
            first = job.log[0]["seq"] if job.log else job.log_seq + 1
            return {
                **self._summary(job),
                "position": self._position(job),
                "command": list(job.display),
                "lines": lines,
                "first_seq": first,
                "next_seq": job.log_seq,
                "paths": {"out": job.out_rel},
            }

    def _summary(self, job: Job) -> dict[str, Any]:
        return {
            "id": job.id,
            "project": job.project_id,
            "state": job.state,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "exit_code": job.exit_code,
            "error": job.error,
            "run_id": job.run_id,
            "run_name": job.run_name,
            "out_rel": job.out_rel,
            "target": job.target,
            "platform": job.platform,
            "summary": job.summary,
            "cases": [dict(case) for case in job.cases],
            "log_lines": job.log_seq,
        }

    def _position(self, job: Job) -> int:
        if job.state != "queued":
            return 0
        ahead = 0
        for other in self._jobs.values():
            if other.id == job.id:
                continue
            if other.state == "queued" and other.created_clock <= job.created_clock:
                ahead += 1
        return ahead + 1

    def _trim(self) -> None:
        finished = [
            job_id
            for job_id in self._order
            if job_id in self._jobs and self._jobs[job_id].state in ("done", "failed")
        ]
        excess = len(self._order) - 50
        for job_id in finished[: max(0, excess)]:
            self._jobs.pop(job_id, None)
            self._order.remove(job_id)

    def _log(self, job: Job, text: str) -> None:
        with self._lock:
            job.log_seq += 1
            job.log.append({"seq": job.log_seq, "text": text})

    def _case(self, job: Job, case_id: str) -> dict[str, Any]:
        for case in job.cases:
            if case["id"] == case_id:
                return case
        case = {"id": case_id, "module": "", "status": "running", "duration_s": None}
        job.cases.append(case)
        return case

    def _progress(self, job: Job, line: str) -> None:
        stripped = line.strip()
        with self._lock:
            match = DRY_CASE_RE.match(stripped)
            if match:
                case = self._case(job, match.group("id"))
                case["module"] = match.group("module")
                case["status"] = "planned"
                return
            match = QUARANTINE_RE.match(stripped)
            if match:
                case = self._case(job, match.group("id"))
                case["status"] = "quarantined"
                case["reason"] = (match.group("reason") or "").strip()
                return
            match = BATCH_RE.match(stripped)
            if match:
                for case in job.cases:
                    if case.get("module") == match.group("module") and case.get("status") == "planned":
                        case["status"] = "running"
                return
            match = CASE_START_RE.match(stripped)
            if match:
                case = self._case(job, match.group("id"))
                case["status"] = "running"
                job.last_case = match.group("id")
                return
            match = OUTCOME_RE.match(line)
            if match:
                case_id = match.group("id") or job.last_case
                if not case_id:
                    return
                case = self._case(job, case_id)
                case["status"] = match.group("status")
                case["duration_s"] = float(match.group("duration"))
                job.last_case = ""
                return

    def _collect_results(self, job: Job) -> None:
        run_dir = job.output_root / job.out_rel
        results_path = run_dir / "results.json"
        if not results_path.is_file():
            return
        try:
            data = json.loads(results_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            job.error = f"results.json ilegible: {exc}"
            return
        if not isinstance(data, dict):
            job.error = "results.json no contiene un objeto JSON"
            return
        job.run_name = job.out_rel
        job.run_id = str(data.get("run_id") or job.out_rel)
        job.summary = catalog.summarize(data)
        cases: list[dict[str, Any]] = []
        for case in data.get("cases") or []:
            if not isinstance(case, dict):
                continue
            cases.append(
                {
                    "id": str(case.get("id") or ""),
                    "module": str(case.get("module") or ""),
                    "status": str(case.get("status") or "desconocido"),
                    "duration_s": float(case.get("duration_s") or 0.0),
                    "attempt_count": int(case.get("attempt_count") or 0),
                    "reason": str(case.get("reason") or ""),
                }
            )
        for case in data.get("quarantined_cases") or []:
            if not isinstance(case, dict):
                continue
            cases.append(
                {
                    "id": str(case.get("id") or ""),
                    "module": str(case.get("module") or ""),
                    "status": "quarantined",
                    "duration_s": None,
                    "attempt_count": 0,
                    "reason": str(case.get("reason") or ""),
                }
            )
        if cases:
            job.cases = cases

    def _loop(self) -> None:
        while True:
            job_id = self._queue.get()
            try:
                if job_id is None:
                    return
                with self._lock:
                    job = self._jobs.get(job_id)
                    if job is None:
                        continue
                    job.state = "running"
                    job.started_at = _now()
                    display = " ".join(job.display)
                self._log(job, f"$ {display}")
                try:
                    self._execute(job)
                except Exception as exc:  # noqa: BLE001
                    with self._lock:
                        job.state = "failed"
                        job.error = f"{type(exc).__name__}: {exc}"
                        job.finished_at = _now()
                    self._log(job, f"ERROR del Studio: {job.error}")
            finally:
                self._queue.task_done()

    def _execute(self, job: Job) -> None:
        argv = [self.config.python, str(self.config.engine_cli), "--project", str(job.config_path), *job.argv]
        process = subprocess.Popen(
            argv,
            cwd=str(job.workdir),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=dict(os.environ),
        )
        with self._lock:
            self._process = process
        try:
            assert process.stdout is not None
            for raw in process.stdout:
                line = raw.rstrip("\n")
                self._log(job, line)
                self._progress(job, line)
            exit_code = process.wait()
        finally:
            if process.stdout is not None:
                process.stdout.close()
            with self._lock:
                self._process = None
        with self._lock:
            job.exit_code = exit_code
            self._collect_results(job)
            job.state = "done" if exit_code == 0 else "failed"
            job.finished_at = _now()
            if exit_code not in (0, None) and not job.error:
                job.error = f"el motor termino con codigo {exit_code}"
            for case in job.cases:
                if case.get("status") == "running":
                    case["status"] = "sin resultado"
        self._log(job, f"Proceso finalizado con codigo {exit_code}.")

    def close(self) -> None:
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
        self._queue.put(None)
        self._worker.join(timeout=5.0)


__all__ = ["Job", "JobManager"]

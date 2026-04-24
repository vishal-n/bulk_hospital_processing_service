"""Thread-safe in-memory store for bulk processing jobs."""

import time
import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from app.models import HospitalResult


@dataclass
class BulkJob:
    batch_id: str
    total: int
    rows: List[HospitalResult] = field(default_factory=list)
    status: str = "pending"           # pending | running | completed | failed
    batch_activated: bool = False
    elapsed_seconds: float = 0.0
    created_at: float = field(default_factory=time.time)
    activation_error: Optional[str] = None

    @property
    def processed(self) -> int:
        return sum(1 for r in self.rows if r.status != "failed")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.rows if r.status == "failed")


class JobStore:
    def __init__(self):
        self._jobs: Dict[str, BulkJob] = {}
        self._lock = threading.Lock()

    def create_job(self, batch_id: str, total: int) -> BulkJob:
        job = BulkJob(batch_id=batch_id, total=total)
        with self._lock:
            self._jobs[batch_id] = job
        return job

    def get_job(self, batch_id: str) -> Optional[BulkJob]:
        return self._jobs.get(batch_id)

    def list_jobs(self) -> list:
        with self._lock:
            return [
                {
                    "batch_id": j.batch_id,
                    "status": j.status,
                    "total": j.total,
                    "processed": j.processed,
                    "failed": j.failed,
                    "batch_activated": j.batch_activated,
                    "elapsed_seconds": round(j.elapsed_seconds, 3),
                    "created_at": j.created_at,
                }
                for j in sorted(self._jobs.values(), key=lambda x: -x.created_at)
            ]

    def set_status(self, batch_id: str, status: str):
        with self._lock:
            job = self._jobs.get(batch_id)
            if job:
                job.status = status

    def record_success(self, batch_id: str, row_num: int, hospital: dict):
        with self._lock:
            job = self._jobs.get(batch_id)
            if not job:
                return
            # Update existing row or append
            for r in job.rows:
                if r.row == row_num:
                    r.hospital_id = hospital.get("id")
                    r.status = "created"
                    r.error = None
                    return
            job.rows.append(HospitalResult(
                row=row_num,
                hospital_id=hospital.get("id"),
                name=hospital.get("name", ""),
                status="created",
            ))

    def record_failure(self, batch_id: str, row_num: int, name: str, error: str):
        with self._lock:
            job = self._jobs.get(batch_id)
            if not job:
                return
            for r in job.rows:
                if r.row == row_num:
                    r.status = "failed"
                    r.error = error
                    return
            job.rows.append(HospitalResult(
                row=row_num,
                name=name,
                status="failed",
                error=error,
            ))

    def mark_activated(self, batch_id: str):
        with self._lock:
            job = self._jobs.get(batch_id)
            if not job:
                return
            job.batch_activated = True
            for r in job.rows:
                if r.status == "created":
                    r.status = "created_and_activated"

    def set_activation_failed(self, batch_id: str, error: str):
        with self._lock:
            job = self._jobs.get(batch_id)
            if job:
                job.activation_error = error

    def finalize(self, batch_id: str, elapsed: float):
        with self._lock:
            job = self._jobs.get(batch_id)
            if not job:
                return
            job.elapsed_seconds = elapsed
            # Sort rows by row number
            job.rows.sort(key=lambda r: r.row)
            # Determine final status
            if job.failed == job.total:
                job.status = "failed"
            else:
                job.status = "completed"

    def reset_for_resume(self, batch_id: str):
        with self._lock:
            job = self._jobs.get(batch_id)
            if job:
                job.status = "pending"
                job.activation_error = None

    def delete_job(self, batch_id: str):
        with self._lock:
            self._jobs.pop(batch_id, None)

    def progress_snapshot(self, batch_id: str) -> dict:
        job = self._jobs.get(batch_id)
        if not job:
            return {"error": "not found"}
        return {
            "batch_id": batch_id,
            "status": job.status,
            "total": job.total,
            "processed": job.processed,
            "failed": job.failed,
            "batch_activated": job.batch_activated,
            "elapsed_seconds": round(job.elapsed_seconds, 3),
            "percent": round((job.processed + job.failed) / max(job.total, 1) * 100, 1),
        }


job_store = JobStore()

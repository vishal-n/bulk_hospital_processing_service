"""
Hospital Bulk Processing System
FastAPI application for bulk CSV upload and hospital record management.
"""

import asyncio
import io
import os
import csv
import uuid
import time
import logging
from contextlib import asynccontextmanager
from typing import Optional

import httpx
from fastapi import FastAPI, File, UploadFile, HTTPException, WebSocket, WebSocketDisconnect, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse

from app.models import (
    BulkCreateResponse,
    HospitalResult,
    ValidationResponse,
    ValidationError,
    BatchSummary,
)
from app.store import job_store
from app.config import settings
from app.csv_validator import validate_csv
from app.hospital_client import HospitalDirectoryClient
from app.websocket_manager import ConnectionManager

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")

ws_manager = ConnectionManager()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Hospital Bulk Processor starting up...")
    yield
    logger.info("Hospital Bulk Processor shutting down...")


app = FastAPI(
    title="Hospital Bulk Processing System",
    description=(
        "A high-performance bulk processing API that integrates with the Hospital Directory API "
        "to handle CSV uploads, batch creation, and activation of hospital records."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── Health ──────────────────────────────────────────────────────────────────

@app.get("/health", tags=["System"])
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "service": "hospital-bulk-processor", "version": "1.0.0"}


# ─── CSV Validation ───────────────────────────────────────────────────────────

@app.post("/hospitals/validate-csv", response_model=ValidationResponse, tags=["Bulk Operations"])
async def validate_csv_endpoint(file: UploadFile = File(...)):
    """
    Validate a CSV file before processing.
    Checks format, required fields, row count limits, and data quality.
    """
    content = await file.read()

    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only .csv files are accepted.")

    result = validate_csv(content)
    return result


# ─── Bulk Create ──────────────────────────────────────────────────────────────

@app.post("/hospitals/bulk", response_model=BulkCreateResponse, tags=["Bulk Operations"])
async def bulk_create_hospitals(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
):
    """
    Upload a CSV file to bulk-create and activate hospital records.

    **CSV Format**: `name,address,phone` (phone is optional)

    **Processing Workflow**:
    1. Validate CSV (max 20 rows)
    2. Generate a unique batch ID
    3. Create each hospital via the Hospital Directory API
    4. Activate the entire batch once all hospitals are created
    5. Return comprehensive results

    Progress can be monitored in real-time via `/ws/bulk-progress/{batch_id}`.
    """
    content = await file.read()

    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only .csv files are accepted.")

    # Validate first
    validation = validate_csv(content)
    if not validation.valid:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "CSV validation failed",
                "errors": [e.dict() for e in validation.errors],
            },
        )

    batch_id = str(uuid.uuid4())
    rows = validation.rows  # already parsed

    # Register job in store
    job_store.create_job(batch_id, len(rows))

    # Run processing in background (non-blocking for large files)
    background_tasks.add_task(process_bulk, batch_id, rows)

    # Wait up to 60 s for completion (synchronous experience for small CSVs)
    start = time.monotonic()
    while time.monotonic() - start < settings.SYNC_WAIT_SECONDS:
        job = job_store.get_job(batch_id)
        if job and job.status in ("completed", "failed"):
            return _build_response(job)
        await asyncio.sleep(0.3)

    # If still running, return current state (caller can poll)
    job = job_store.get_job(batch_id)
    return _build_response(job)


# ─── Progress / Status ────────────────────────────────────────────────────────

@app.get("/hospitals/bulk/{batch_id}/status", response_model=BulkCreateResponse, tags=["Bulk Operations"])
async def get_bulk_status(batch_id: str):
    """Poll the status of a running or completed bulk job."""
    job = job_store.get_job(batch_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")
    return _build_response(job)


@app.post("/hospitals/bulk/{batch_id}/resume", response_model=BulkCreateResponse, tags=["Bulk Operations"])
async def resume_bulk_job(batch_id: str, background_tasks: BackgroundTasks):
    """
    Resume a failed bulk job — retries only the hospitals that failed.
    """
    job = job_store.get_job(batch_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")
    if job.status == "completed":
        raise HTTPException(status_code=400, detail="Batch already completed successfully.")
    if job.status == "running":
        raise HTTPException(status_code=400, detail="Batch is currently running.")

    failed_rows = [r for r in job.rows if r.status == "failed"]
    if not failed_rows:
        raise HTTPException(status_code=400, detail="No failed rows to resume.")

    job_store.reset_for_resume(batch_id)
    background_tasks.add_task(resume_processing, batch_id, failed_rows)

    start = time.monotonic()
    while time.monotonic() - start < settings.SYNC_WAIT_SECONDS:
        job = job_store.get_job(batch_id)
        if job and job.status in ("completed", "failed"):
            return _build_response(job)
        await asyncio.sleep(0.3)

    return _build_response(job_store.get_job(batch_id))


# ─── Batch Management (proxy convenience endpoints) ───────────────────────────

@app.get("/hospitals/batches", tags=["Batch Management"])
async def list_batches():
    """List all tracked batch jobs (in-memory)."""
    return job_store.list_jobs()


@app.delete("/hospitals/bulk/{batch_id}", tags=["Batch Management"])
async def delete_batch(batch_id: str):
    """Delete all hospitals in a batch via the Hospital Directory API and remove local job record."""
    job = job_store.get_job(batch_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")

    async with HospitalDirectoryClient() as client:
        result = await client.delete_batch(batch_id)

    job_store.delete_job(batch_id)
    return {"message": f"Batch '{batch_id}' deleted.", "upstream": result}


# ─── WebSocket ────────────────────────────────────────────────────────────────

@app.websocket("/ws/bulk-progress/{batch_id}")
async def websocket_progress(websocket: WebSocket, batch_id: str):
    """
    WebSocket endpoint for real-time progress updates on a bulk job.
    Sends JSON messages whenever a hospital is processed or the job completes.
    """
    await ws_manager.connect(batch_id, websocket)
    try:
        while True:
            job = job_store.get_job(batch_id)
            if not job:
                await websocket.send_json({"error": "batch not found"})
                break
            await websocket.send_json(job_store.progress_snapshot(batch_id))
            if job.status in ("completed", "failed"):
                break
            await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        pass
    finally:
        ws_manager.disconnect(batch_id, websocket)


# ─── Internal helpers ─────────────────────────────────────────────────────────

async def process_bulk(batch_id: str, rows: list[dict]):
    """Core processing logic: create hospitals then activate batch."""
    job_store.set_status(batch_id, "running")
    start_time = time.monotonic()

    async with HospitalDirectoryClient() as client:
        # Step 1: Create hospitals concurrently (with bounded concurrency)
        sem = asyncio.Semaphore(settings.MAX_CONCURRENCY)

        async def create_one(row_num: int, row: dict):
            async with sem:
                try:
                    hospital = await client.create_hospital(
                        name=row["name"],
                        address=row.get("address", ""),
                        phone=row.get("phone"),
                        batch_id=batch_id,
                    )
                    job_store.record_success(batch_id, row_num, hospital)
                    await ws_manager.broadcast(batch_id, job_store.progress_snapshot(batch_id))
                except Exception as exc:
                    logger.error("Row %d failed: %s", row_num, exc)
                    job_store.record_failure(batch_id, row_num, row.get("name", ""), str(exc))
                    await ws_manager.broadcast(batch_id, job_store.progress_snapshot(batch_id))

        await asyncio.gather(*[create_one(i + 1, row) for i, row in enumerate(rows)])

        # Step 2: Activate batch if at least one hospital was created
        job = job_store.get_job(batch_id)
        any_success = any(r.status != "failed" for r in job.rows)

        if any_success:
            try:
                await client.activate_batch(batch_id)
                job_store.mark_activated(batch_id)
            except Exception as exc:
                logger.error("Batch activation failed: %s", exc)
                job_store.set_activation_failed(batch_id, str(exc))

    elapsed = time.monotonic() - start_time
    job_store.finalize(batch_id, elapsed)
    await ws_manager.broadcast(batch_id, job_store.progress_snapshot(batch_id))


async def resume_processing(batch_id: str, failed_rows: list):
    """Retry only failed rows then re-attempt activation."""
    job_store.set_status(batch_id, "running")
    start_time = time.monotonic()

    async with HospitalDirectoryClient() as client:
        sem = asyncio.Semaphore(settings.MAX_CONCURRENCY)

        async def retry_one(result):
            async with sem:
                try:
                    hospital = await client.create_hospital(
                        name=result.name,
                        address="",
                        phone=None,
                        batch_id=batch_id,
                    )
                    job_store.record_success(batch_id, result.row, hospital)
                    await ws_manager.broadcast(batch_id, job_store.progress_snapshot(batch_id))
                except Exception as exc:
                    job_store.record_failure(batch_id, result.row, result.name, str(exc))

        await asyncio.gather(*[retry_one(r) for r in failed_rows])

        job = job_store.get_job(batch_id)
        any_success = any(r.status != "failed" for r in job.rows)
        if any_success:
            try:
                await client.activate_batch(batch_id)
                job_store.mark_activated(batch_id)
            except Exception as exc:
                job_store.set_activation_failed(batch_id, str(exc))

    elapsed = time.monotonic() - start_time
    job_store.finalize(batch_id, elapsed)
    await ws_manager.broadcast(batch_id, job_store.progress_snapshot(batch_id))


def _build_response(job) -> BulkCreateResponse:
    return BulkCreateResponse(
        batch_id=job.batch_id,
        status=job.status,
        total_hospitals=job.total,
        processed_hospitals=job.processed,
        failed_hospitals=job.failed,
        processing_time_seconds=round(job.elapsed_seconds, 3),
        batch_activated=job.batch_activated,
        hospitals=job.rows,
    )

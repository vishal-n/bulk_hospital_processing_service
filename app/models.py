"""Pydantic models for the Hospital Bulk Processing System."""

from typing import Optional, List, Any
from pydantic import BaseModel


class HospitalResult(BaseModel):
    row: int
    hospital_id: Optional[int] = None
    name: str
    status: str  # "created_and_activated" | "failed" | "created"
    error: Optional[str] = None


class BulkCreateResponse(BaseModel):
    batch_id: str
    status: str  # "pending" | "running" | "completed" | "failed"
    total_hospitals: int
    processed_hospitals: int
    failed_hospitals: int
    processing_time_seconds: float
    batch_activated: bool
    hospitals: List[HospitalResult] = []


class ValidationError(BaseModel):
    row: Optional[int] = None
    field: Optional[str] = None
    message: str


class ValidationResponse(BaseModel):
    valid: bool
    row_count: int
    errors: List[ValidationError] = []
    rows: List[dict] = []  # parsed rows (only populated when valid)
    warnings: List[str] = []


class BatchSummary(BaseModel):
    batch_id: str
    status: str
    total: int
    processed: int
    failed: int
    batch_activated: bool
    elapsed_seconds: float

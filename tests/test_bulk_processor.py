"""
Comprehensive test suite for the Hospital Bulk Processing System.

Run with:
    pytest tests/ -v --tb=short
"""

import asyncio
import io
import csv
import uuid
from unittest.mock import AsyncMock, patch, MagicMock

import pytest
from fastapi.testclient import TestClient
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.csv_validator import validate_csv
from app.store import JobStore
from app.models import HospitalResult


# ─── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    return TestClient(app)


def make_csv(rows: list[dict], include_phone: bool = True) -> bytes:
    buf = io.StringIO()
    fields = ["name", "address"] + (["phone"] if include_phone else [])
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


SAMPLE_ROWS = [
    {"name": "General Hospital", "address": "123 Main St", "phone": "555-1234"},
    {"name": "City Medical Center", "address": "456 Oak Ave", "phone": "555-5678"},
    {"name": "Downtown Clinic", "address": "789 Elm Blvd", "phone": ""},
]


# ─── Health check ─────────────────────────────────────────────────────────────

def test_health_check(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "healthy"
    assert data["version"] == "1.0.0"


# ─── CSV Validation unit tests ────────────────────────────────────────────────

class TestCsvValidation:
    def test_valid_csv_with_phone(self):
        result = validate_csv(make_csv(SAMPLE_ROWS))
        assert result.valid is True
        assert result.row_count == 3
        assert len(result.rows) == 3

    def test_valid_csv_without_phone_column(self):
        result = validate_csv(make_csv(SAMPLE_ROWS, include_phone=False))
        assert result.valid is True

    def test_missing_name_column(self):
        bad = b"address,phone\n123 Main St,555-1234\n"
        result = validate_csv(bad)
        assert result.valid is False
        assert any("name" in e.message.lower() for e in result.errors)

    def test_missing_address_column(self):
        bad = b"name,phone\nHospital A,555-0000\n"
        result = validate_csv(bad)
        assert result.valid is False
        assert any("address" in e.message.lower() for e in result.errors)

    def test_empty_name_field(self):
        bad_rows = [{"name": "", "address": "123 Main St", "phone": ""}]
        result = validate_csv(make_csv(bad_rows))
        assert result.valid is False
        assert any("name" in e.field for e in result.errors if e.field)

    def test_empty_address_field(self):
        bad_rows = [{"name": "Hospital A", "address": "", "phone": ""}]
        result = validate_csv(make_csv(bad_rows))
        assert result.valid is False
        assert any("address" in e.field for e in result.errors if e.field)

    def test_exceeds_max_rows(self):
        many = [{"name": f"Hospital {i}", "address": f"{i} Main St", "phone": ""} for i in range(25)]
        result = validate_csv(make_csv(many))
        assert result.valid is False
        assert any("20" in e.message for e in result.errors)

    def test_exactly_max_rows(self):
        exact = [{"name": f"Hospital {i}", "address": f"{i} Main St", "phone": ""} for i in range(20)]
        result = validate_csv(make_csv(exact))
        assert result.valid is True
        assert result.row_count == 20

    def test_empty_file(self):
        result = validate_csv(b"")
        assert result.valid is False

    def test_header_only(self):
        result = validate_csv(b"name,address,phone\n")
        assert result.valid is False
        assert any("no data" in e.message.lower() for e in result.errors)

    def test_invalid_utf8(self):
        result = validate_csv(b"\xff\xfe bad bytes")
        assert result.valid is False

    def test_bom_utf8(self):
        """UTF-8 with BOM (Excel export) should work."""
        content = "\ufeffname,address\nHospital A,123 Main St\n".encode("utf-8-sig")
        result = validate_csv(content)
        assert result.valid is True


# ─── CSV Validation endpoint ──────────────────────────────────────────────────

class TestValidateEndpoint:
    def test_validate_valid_csv(self, client):
        resp = client.post(
            "/hospitals/validate-csv",
            files={"file": ("hospitals.csv", make_csv(SAMPLE_ROWS), "text/csv")},
        )
        assert resp.status_code == 200
        assert resp.json()["valid"] is True

    def test_validate_invalid_csv(self, client):
        bad = b"name,phone\nHospital A,555-0000\n"
        resp = client.post(
            "/hospitals/validate-csv",
            files={"file": ("hospitals.csv", bad, "text/csv")},
        )
        assert resp.status_code == 200
        assert resp.json()["valid"] is False

    def test_validate_wrong_extension(self, client):
        resp = client.post(
            "/hospitals/validate-csv",
            files={"file": ("hospitals.txt", make_csv(SAMPLE_ROWS), "text/plain")},
        )
        assert resp.status_code == 400


# ─── Job Store unit tests ─────────────────────────────────────────────────────

class TestJobStore:
    def setup_method(self):
        self.store = JobStore()
        self.batch_id = str(uuid.uuid4())

    def test_create_job(self):
        job = self.store.create_job(self.batch_id, 5)
        assert job.batch_id == self.batch_id
        assert job.total == 5
        assert job.status == "pending"

    def test_record_success(self):
        self.store.create_job(self.batch_id, 2)
        self.store.record_success(self.batch_id, 1, {"id": 101, "name": "Hospital A"})
        job = self.store.get_job(self.batch_id)
        assert job.processed == 1
        assert job.rows[0].hospital_id == 101

    def test_record_failure(self):
        self.store.create_job(self.batch_id, 2)
        self.store.record_failure(self.batch_id, 1, "Bad Hospital", "Connection timeout")
        job = self.store.get_job(self.batch_id)
        assert job.failed == 1
        assert "timeout" in job.rows[0].error.lower()

    def test_mark_activated(self):
        self.store.create_job(self.batch_id, 1)
        self.store.record_success(self.batch_id, 1, {"id": 101, "name": "Hospital A"})
        self.store.mark_activated(self.batch_id)
        job = self.store.get_job(self.batch_id)
        assert job.batch_activated is True
        assert job.rows[0].status == "created_and_activated"

    def test_finalize_completed(self):
        self.store.create_job(self.batch_id, 2)
        self.store.record_success(self.batch_id, 1, {"id": 101, "name": "Hospital A"})
        self.store.record_success(self.batch_id, 2, {"id": 102, "name": "Hospital B"})
        self.store.finalize(self.batch_id, 1.5)
        job = self.store.get_job(self.batch_id)
        assert job.status == "completed"
        assert job.elapsed_seconds == 1.5

    def test_finalize_all_failed(self):
        self.store.create_job(self.batch_id, 1)
        self.store.record_failure(self.batch_id, 1, "Hospital A", "error")
        self.store.finalize(self.batch_id, 0.5)
        job = self.store.get_job(self.batch_id)
        assert job.status == "failed"

    def test_progress_snapshot(self):
        self.store.create_job(self.batch_id, 4)
        self.store.record_success(self.batch_id, 1, {"id": 1, "name": "A"})
        self.store.record_success(self.batch_id, 2, {"id": 2, "name": "B"})
        snap = self.store.progress_snapshot(self.batch_id)
        assert snap["processed"] == 2
        assert snap["percent"] == 50.0

    def test_list_jobs(self):
        self.store.create_job(self.batch_id, 3)
        jobs = self.store.list_jobs()
        assert any(j["batch_id"] == self.batch_id for j in jobs)

    def test_delete_job(self):
        self.store.create_job(self.batch_id, 1)
        self.store.delete_job(self.batch_id)
        assert self.store.get_job(self.batch_id) is None


# ─── Bulk Create endpoint (mocked upstream) ───────────────────────────────────

class TestBulkCreate:
    """Integration tests with mocked Hospital Directory API."""

    def _mock_client(self, hospital_counter=None):
        """Return a mock HospitalDirectoryClient."""
        counter = hospital_counter or [100]

        async def fake_create(name, address, phone, batch_id):
            counter[0] += 1
            return {"id": counter[0], "name": name, "active": False}

        async def fake_activate(batch_id):
            return {"activated": True}

        mock = AsyncMock()
        mock.create_hospital.side_effect = fake_create
        mock.activate_batch.side_effect = fake_activate
        mock.__aenter__ = AsyncMock(return_value=mock)
        mock.__aexit__ = AsyncMock(return_value=False)
        return mock

    def test_bulk_create_success(self, client):
        with patch("app.main.HospitalDirectoryClient", return_value=self._mock_client()):
            resp = client.post(
                "/hospitals/bulk",
                files={"file": ("hospitals.csv", make_csv(SAMPLE_ROWS), "text/csv")},
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_hospitals"] == 3
        assert data["batch_activated"] is True
        assert data["failed_hospitals"] == 0
        assert len(data["hospitals"]) == 3
        assert all(h["status"] == "created_and_activated" for h in data["hospitals"])

    def test_bulk_create_wrong_extension(self, client):
        resp = client.post(
            "/hospitals/bulk",
            files={"file": ("hospitals.txt", make_csv(SAMPLE_ROWS), "text/csv")},
        )
        assert resp.status_code == 400

    def test_bulk_create_invalid_csv(self, client):
        bad = b"name,phone\nHospital A,555\n"
        resp = client.post(
            "/hospitals/bulk",
            files={"file": ("hospitals.csv", bad, "text/csv")},
        )
        assert resp.status_code == 422

    def test_bulk_create_exceeds_limit(self, client):
        many = [{"name": f"Hospital {i}", "address": f"{i} St", "phone": ""} for i in range(25)]
        resp = client.post(
            "/hospitals/bulk",
            files={"file": ("hospitals.csv", make_csv(many), "text/csv")},
        )
        assert resp.status_code == 422

    def test_bulk_status_not_found(self, client):
        resp = client.get(f"/hospitals/bulk/{uuid.uuid4()}/status")
        assert resp.status_code == 404

    def test_bulk_status_found(self, client):
        with patch("app.main.HospitalDirectoryClient", return_value=self._mock_client()):
            resp = client.post(
                "/hospitals/bulk",
                files={"file": ("hospitals.csv", make_csv(SAMPLE_ROWS[:1]), "text/csv")},
            )
        batch_id = resp.json()["batch_id"]
        status_resp = client.get(f"/hospitals/bulk/{batch_id}/status")
        assert status_resp.status_code == 200

    def test_list_batches(self, client):
        resp = client.get("/hospitals/batches")
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    def test_partial_failure_still_activates(self, client):
        """If some hospitals fail, the batch should still activate for successful ones."""
        call_count = [0]

        async def sometimes_fail(name, address, phone, batch_id):
            call_count[0] += 1
            if call_count[0] == 2:
                raise Exception("Simulated upstream error")
            return {"id": call_count[0] * 10, "name": name}

        async def fake_activate(batch_id):
            return {"activated": True}

        mock = AsyncMock()
        mock.create_hospital.side_effect = sometimes_fail
        mock.activate_batch.side_effect = fake_activate
        mock.__aenter__ = AsyncMock(return_value=mock)
        mock.__aexit__ = AsyncMock(return_value=False)

        with patch("app.main.HospitalDirectoryClient", return_value=mock):
            resp = client.post(
                "/hospitals/bulk",
                files={"file": ("hospitals.csv", make_csv(SAMPLE_ROWS), "text/csv")},
            )

        data = resp.json()
        assert data["failed_hospitals"] == 1
        assert data["processed_hospitals"] == 2
        assert data["batch_activated"] is True


# ─── Resume endpoint ──────────────────────────────────────────────────────────

class TestResume:
    def test_resume_completed_batch_rejected(self, client):
        """Cannot resume a completed batch."""
        from app.store import job_store
        batch_id = str(uuid.uuid4())
        job_store.create_job(batch_id, 1)
        job_store.record_success(batch_id, 1, {"id": 1, "name": "Hospital A"})
        job_store.finalize(batch_id, 0.1)

        resp = client.post(f"/hospitals/bulk/{batch_id}/resume")
        assert resp.status_code == 400

    def test_resume_nonexistent_batch(self, client):
        resp = client.post(f"/hospitals/bulk/{uuid.uuid4()}/resume")
        assert resp.status_code == 404

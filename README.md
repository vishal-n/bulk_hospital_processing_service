# Hospital Bulk Processing System

FastAPI service for validating CSV uploads and bulk-creating hospital records through an upstream Hospital Directory API.

## Features

- Validate CSV files before processing (`name,address,phone` where `phone` is optional)
- Bulk-create hospitals with bounded async concurrency
- Activate batches after successful creation
- Check status and resume failed batches
- Stream progress updates over WebSocket

## System Design
  ![Architecture](assets/system_design.png)

## Tech Stack

- Python 3.11
- FastAPI + Uvicorn
- Pydantic / pydantic-settings
- httpx
- pytest

## Project Structure

- `app/main.py` - FastAPI app and endpoints
- `app/csv_validator.py` - CSV validation rules
- `app/hospital_client.py` - upstream API client
- `app/store.py` - in-memory job state
- `tests/test_bulk_processor.py` - test suite

## Configuration

Set environment variables (or use a `.env` file):

- `HOSPITAL_API_BASE_URL` (default: `https://hospital-directory.onrender.com`)
- `MAX_CSV_ROWS` (default: `20`)
- `MAX_CONCURRENCY` (default: `5`)
- `SYNC_WAIT_SECONDS` (default: `90.0`)
- `HTTP_TIMEOUT` (default: `30.0`)

## Run Locally

1. Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Start the API:

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

4. Open:

- API docs: [http://localhost:8000/docs](http://localhost:8000/docs)
- Health check: [http://localhost:8000/health](http://localhost:8000/health)

## Run with Docker

Build and run:

```bash
docker compose up --build
```

Service will be available at `http://localhost:8000`.

## API Endpoints

- `GET /health` - service health
- `POST /hospitals/validate-csv` - validate CSV file
- `POST /hospitals/bulk` - bulk create hospitals
- `GET /hospitals/bulk/{batch_id}/status` - fetch batch status
- `POST /hospitals/bulk/{batch_id}/resume` - retry failed rows
- `GET /hospitals/batches` - list tracked jobs
- `DELETE /hospitals/bulk/{batch_id}` - delete batch
- `WS /ws/bulk-progress/{batch_id}` - real-time progress

## CSV Format

Required headers:

```csv
name,address,phone
General Hospital,123 Main St,555-1234
City Medical Center,456 Oak Ave,555-5678
Downtown Clinic,789 Elm Blvd,
```

Notes:

- `name` and `address` are required for every row
- `phone` is optional
- Row limit is controlled by `MAX_CSV_ROWS` (default `20`)

## Running Tests

```bash
pytest tests/ -v --tb=short
```

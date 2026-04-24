"""CSV validation logic for the hospital bulk processor."""

import csv
import io
from typing import List

from app.models import ValidationResponse, ValidationError
from app.config import settings


REQUIRED_FIELDS = {"name", "address"}
OPTIONAL_FIELDS = {"phone"}
ALL_KNOWN_FIELDS = REQUIRED_FIELDS | OPTIONAL_FIELDS


def validate_csv(content: bytes) -> ValidationResponse:
    """
    Validate raw CSV bytes.

    Rules:
    - Must be valid, parseable CSV
    - Must have a header row with at least `name` and `address`
    - Must not exceed MAX_CSV_ROWS data rows
    - `name` must be non-empty for every row
    - `address` must be non-empty for every row
    - Phone numbers are validated loosely (digits / dashes / spaces / parentheses)
    """
    errors: List[ValidationError] = []
    warnings: List[str] = []
    rows: List[dict] = []

    try:
        text = content.decode("utf-8-sig")  # handle BOM
    except UnicodeDecodeError:
        return ValidationResponse(
            valid=False,
            row_count=0,
            errors=[ValidationError(message="File is not valid UTF-8 encoded text.")],
        )

    try:
        reader = csv.DictReader(io.StringIO(text))
        fieldnames = reader.fieldnames
    except Exception as exc:
        return ValidationResponse(
            valid=False,
            row_count=0,
            errors=[ValidationError(message=f"Cannot parse CSV: {exc}")],
        )

    if not fieldnames:
        return ValidationResponse(
            valid=False,
            row_count=0,
            errors=[ValidationError(message="CSV file appears to be empty or missing a header row.")],
        )

    # Normalize header names
    normalized = {f.strip().lower() for f in fieldnames}

    missing_required = REQUIRED_FIELDS - normalized
    if missing_required:
        errors.append(ValidationError(
            message=f"Missing required column(s): {', '.join(sorted(missing_required))}. "
                    f"Header must include: name, address (phone is optional)."
        ))
        return ValidationResponse(valid=False, row_count=0, errors=errors)

    unknown = normalized - ALL_KNOWN_FIELDS
    if unknown:
        warnings.append(f"Unknown column(s) will be ignored: {', '.join(sorted(unknown))}")

    try:
        all_rows = list(reader)
    except Exception as exc:
        return ValidationResponse(
            valid=False,
            row_count=0,
            errors=[ValidationError(message=f"Error reading CSV rows: {exc}")],
        )

    row_count = len(all_rows)

    if row_count == 0:
        errors.append(ValidationError(message="CSV file contains no data rows."))
        return ValidationResponse(valid=False, row_count=0, errors=errors)

    if row_count > settings.MAX_CSV_ROWS:
        errors.append(ValidationError(
            message=f"CSV exceeds maximum of {settings.MAX_CSV_ROWS} rows. Found {row_count} rows."
        ))
        return ValidationResponse(valid=False, row_count=row_count, errors=errors)

    # Per-row validation
    for i, raw_row in enumerate(all_rows, start=2):  # row 2 = first data row
        row: dict = {k.strip().lower(): (v or "").strip() for k, v in raw_row.items() if k}

        name = row.get("name", "")
        address = row.get("address", "")
        phone = row.get("phone", "")

        if not name:
            errors.append(ValidationError(row=i, field="name", message=f"Row {i}: 'name' is required and cannot be empty."))
        if not address:
            errors.append(ValidationError(row=i, field="address", message=f"Row {i}: 'address' is required and cannot be empty."))
        if phone and not _is_valid_phone(phone):
            warnings.append(f"Row {i}: phone '{phone}' has an unusual format — it will still be accepted.")

        rows.append({
            "name": name,
            "address": address,
            "phone": phone or None,
        })

    valid = len(errors) == 0
    return ValidationResponse(
        valid=valid,
        row_count=row_count,
        errors=errors,
        rows=rows if valid else [],
        warnings=warnings,
    )


def _is_valid_phone(phone: str) -> bool:
    """Loose phone validation: allows digits, spaces, dashes, dots, parentheses, +."""
    import re
    return bool(re.match(r"^[\d\s\-().+]{7,20}$", phone))

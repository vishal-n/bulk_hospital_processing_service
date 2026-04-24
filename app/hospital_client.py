"""Async HTTP client for the Hospital Directory API."""

import logging
from typing import Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class HospitalDirectoryClient:
    """Async context-manager HTTP client wrapping the Hospital Directory API."""

    def __init__(self):
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(
            base_url=settings.HOSPITAL_API_BASE_URL,
            timeout=settings.HTTP_TIMEOUT,
            headers={"Content-Type": "application/json"},
        )
        return self

    async def __aexit__(self, *args):
        if self._client:
            await self._client.aclose()

    async def create_hospital(
        self,
        name: str,
        address: str,
        phone: Optional[str],
        batch_id: str,
    ) -> dict:
        """POST /hospitals/ — create a single hospital record."""
        payload = {
            "name": name,
            "address": address,
            "creation_batch_id": batch_id,
        }
        if phone:
            payload["phone"] = phone

        response = await self._client.post("/hospitals/", json=payload)
        self._raise_for_status(response, f"create hospital '{name}'")
        return response.json()

    async def activate_batch(self, batch_id: str) -> dict:
        """PATCH /hospitals/batch/{batch_id}/activate"""
        response = await self._client.patch(f"/hospitals/batch/{batch_id}/activate")
        self._raise_for_status(response, f"activate batch '{batch_id}'")
        return response.json()

    async def get_batch(self, batch_id: str) -> list:
        """GET /hospitals/batch/{batch_id}"""
        response = await self._client.get(f"/hospitals/batch/{batch_id}")
        self._raise_for_status(response, f"get batch '{batch_id}'")
        return response.json()

    async def delete_batch(self, batch_id: str) -> dict:
        """DELETE /hospitals/batch/{batch_id}"""
        response = await self._client.delete(f"/hospitals/batch/{batch_id}")
        self._raise_for_status(response, f"delete batch '{batch_id}'")
        return response.json()

    @staticmethod
    def _raise_for_status(response: httpx.Response, context: str):
        if response.status_code >= 400:
            try:
                detail = response.json()
            except Exception:
                detail = response.text
            raise httpx.HTTPStatusError(
                f"Upstream API error during {context}: {response.status_code} — {detail}",
                request=response.request,
                response=response,
            )

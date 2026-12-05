"""API client for het.uz."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import aiohttp

from .const import API_BASE_URL, USER_AGENT

_LOGGER = logging.getLogger(__name__)


class HetUzAuthError(Exception):
    """Authentication failed."""


class HetUzApiError(Exception):
    """API error."""


def _is_success(response: Any) -> bool:
    """Check if API response indicates success."""
    if isinstance(response, str):
        return "Successfully" in response
    if isinstance(response, dict):
        message = response.get("message", "")
        return "Successfully" in str(message) or "Successfully" in str(response)
    return False


class HetUzApi:
    """Client for the het.uz household consumer API."""

    def __init__(
        self,
        login: str,
        password: str,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        """Initialize the API client."""
        self._login = login
        self._password = password
        self._session = session
        self._own_session = session is None
        self._access_token: str | None = None
        self._coato_code: str | None = None
        self._token_expires_at: float | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            connector = aiohttp.TCPConnector(ssl=False)
            self._session = aiohttp.ClientSession(
                headers={"User-Agent": USER_AGENT},
                connector=connector,
            )
        return self._session

    async def close(self) -> None:
        """Close the HTTP session if owned by this client."""
        if self._own_session and self._session:
            await self._session.close()
            self._session = None

    def _is_token_valid(self) -> bool:
        if not self._access_token or self._token_expires_at is None:
            return False
        return self._token_expires_at > datetime.now(UTC).timestamp()

    def update_auth_from_storage(self, auth_data: dict[str, Any]) -> None:
        """Restore cached authentication from storage."""
        self._access_token = auth_data.get("access_token")
        self._coato_code = auth_data.get("coato_code")
        self._token_expires_at = auth_data.get("token_expires_at")

    def get_auth_for_storage(self) -> dict[str, Any]:
        """Return authentication data for persistent storage."""
        return {
            "access_token": self._access_token,
            "coato_code": self._coato_code,
            "token_expires_at": self._token_expires_at,
        }

    async def authenticate(self, *, force: bool = False) -> None:
        """Authenticate and cache the access token."""
        if not force and self._is_token_valid():
            return

        session = await self._get_session()
        url = f"{API_BASE_URL}/user-login"
        payload = {"login": self._login, "password": self._password}
        headers = {
            "Content-Type": "application/json",
            "Connection": "keep-alive",
            "Keep-Alive": "timeout=5, max=100",
        }

        try:
            async with session.post(
                url,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:
                data = await response.json(content_type=None)
        except aiohttp.ClientError as err:
            raise HetUzApiError(f"Login request failed: {err}") from err

        if not _is_success(data):
            _LOGGER.debug("Login failed for account %s: %s", self._login, data)
            raise HetUzAuthError("Invalid login or password")

        token_data = data.get("data", {})
        self._access_token = token_data.get("accessToken")
        self._coato_code = token_data.get("coatoCode")
        expires_in = token_data.get("expiresIn", 3600)
        timestamp = float(data.get("timestamp", datetime.now(UTC).timestamp()))
        if timestamp > 1e11:
            # The API sends milliseconds; without this the token never looks expired.
            timestamp /= 1000
        self._token_expires_at = timestamp + float(expires_in)

        if not self._access_token or not self._coato_code:
            raise HetUzAuthError("Incomplete authentication response")

    async def get_consumer_state(self) -> dict[str, Any]:
        """Fetch current consumer state from the API."""
        await self.authenticate()

        session = await self._get_session()
        url = f"{API_BASE_URL}/consumer-state"
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Coato-Code": self._coato_code,
            "Connection": "keep-alive",
            "Keep-Alive": "timeout=5, max=100",
        }

        data = await self._request_consumer_state(session, url, headers)

        if not _is_success(data):
            await self.authenticate(force=True)
            headers["Authorization"] = f"Bearer {self._access_token}"
            headers["Coato-Code"] = self._coato_code
            data = await self._request_consumer_state(session, url, headers)

        if not _is_success(data):
            raise HetUzApiError(f"Failed to get consumer state: {data}")

        return data.get("data", {})

    async def _get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a cabinet endpoint; log in again once if the token is refused."""
        await self.authenticate()
        session = await self._get_session()
        for attempt in (1, 2):
            headers = {
                "Authorization": f"Bearer {self._access_token}",
                "Coato-Code": self._coato_code or "",
                "lang": "RU",
            }
            try:
                async with session.get(
                    f"{API_BASE_URL}/{path}",
                    params=params,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as response:
                    status = response.status
                    try:
                        data = await response.json(content_type=None)
                    except ValueError:
                        data = None
            except aiohttp.ClientError as err:
                raise HetUzApiError(f"{path} request failed: {err}") from err
            refused = status in (401, 403) or (
                isinstance(data, dict) and data.get("status") not in (None, 1000)
            )
            if status == 200 and not refused and data is not None:
                return data
            if refused and attempt == 1:
                await self.authenticate(force=True)
                continue
            raise HetUzApiError(f"{path} failed: HTTP {status}")
        raise HetUzApiError(f"{path} failed")

    async def get_monthly_by_tariff(self, year: int) -> list[dict[str, Any]]:
        """Closed months of a year: kWh, charge and tariff steps."""
        data = await self._get_json("get-monthly-consumption-by-tariff-new", {"year": year})
        return list((data or {}).get("data") or [])

    async def get_eco_monthly(self, year: int) -> list[dict[str, Any]]:
        """Given to the grid by month (solar panels): ecoKwh and kwh, already in kWh."""
        data = await self._get_json("eco-monthly-consumption", {"year": year})
        return list(((data or {}).get("data") or {}).get("dailyEcoKwhByYear") or [])

    async def get_readings_page(self, page: int, size: int) -> dict[str, Any]:
        """Daily meter readings, newest first (Spring page: content, last, totalElements)."""
        return await self._get_json(
            "reading-histories", {"page": page, "size": size, "sort": "readingDate,DESC"}
        ) or {}

    async def get_payments_page(self, page: int, size: int) -> dict[str, Any]:
        """Received payments, newest first (Spring page)."""
        return await self._get_json("payments-page", {"page": page, "size": size}) or {}

    async def _request_consumer_state(
        self,
        session: aiohttp.ClientSession,
        url: str,
        headers: dict[str, str],
    ) -> Any:
        try:
            async with session.get(
                url,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:
                return await response.json(content_type=None)
        except aiohttp.ClientError as err:
            raise HetUzApiError(f"Consumer state request failed: {err}") from err

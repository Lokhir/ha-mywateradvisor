"""
API client for My Water Advisor / Harmony Encore MDM.

Endpoint base: https://customerportal-api.harmonyencoremdm.com

HOW TO CONFIRM ENDPOINTS:
  Open mywateradvisor2.com in Chrome → DevTools → Network → Fetch/XHR
  Log in and browse to your usage page.  Look for requests to
  customerportal-api.harmonyencoremdm.com and note:
    • The login path and request body shape
    • The account/meter info path
    • The consumption data path and query params (date range, interval)

  Update LOGIN_PATH, ACCOUNT_PATH, and CONSUMPTION_PATH below if they differ.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://customerportal-api.harmonyencoremdm.com"

# ── Endpoint paths ─────────────────────────────────────────────────────────────
# Adjust these after inspecting browser network traffic.
LOGIN_PATH = "/consumer/login"
ACCOUNT_PATH = "/consumer/me"
METERS_PATH = "/consumer/meters"
CONSUMPTION_PATH = "/consumption"
# ──────────────────────────────────────────────────────────────────────────────

REQUEST_TIMEOUT = 30


class CannotConnectError(Exception):
    """Raised when the API host is unreachable."""


class InvalidAuthError(Exception):
    """Raised when credentials are rejected."""


class ApiError(Exception):
    """Raised for unexpected API responses."""


class MyWaterAdvisorApiClient:
    """Async API client for Harmony Encore MDM customer portal."""

    def __init__(
        self,
        email: str,
        password: str,
        session: aiohttp.ClientSession,
        base_url: str = BASE_URL,
        timezone: Any = None,
    ) -> None:
        self._email = email
        self._password = password
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._token: str | None = None
        self._account_id: str | None = None
        self._meter_id: str | None = None
        # HA timezone used to compute local "today" — avoids UTC clock skew
        self._timezone = timezone

    # ── Auth ──────────────────────────────────────────────────────────────────

    def _local_now(self) -> datetime:
        """Return the current time in the HA local timezone (not UTC)."""
        if self._timezone is not None:
            import zoneinfo
            try:
                return datetime.now(zoneinfo.ZoneInfo(str(self._timezone)))
            except Exception:
                pass
        return datetime.now()

    def _local_today(self) -> date:
        """Return today's date in the HA local timezone (not UTC)."""
        return self._local_now().date()

    async def authenticate(self) -> None:
        """Log in and cache the bearer token."""
        import json
        import uuid
        url = f"{self._base_url}{LOGIN_PATH}"
        device_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, self._email))
        payload = {
            "email": self._email,
            "pw": self._password,
            "deviceId": device_id,
            "type": 1,
            "osType": 3,
            "app": "3a869241-d476-40f6-a923-d789d63db11d",
        }
        _LOGGER.debug(
            "Login payload (password redacted): %s",
            {**payload, "pw": "***"},
        )

        try:
            async with self._session.post(
                url,
                data=json.dumps(payload),
                headers={"Content-Type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status == 401:
                    text = await resp.text()
                    _LOGGER.error("Login 401 response body: %s", text)
                    raise InvalidAuthError("Invalid email or password")
                if resp.status >= 400:
                    text = await resp.text()
                    _LOGGER.error("Login %s response body: %s", resp.status, text)
                    raise ApiError(f"Login failed ({resp.status}): {text}")
                data = await resp.json(content_type=None)
        except aiohttp.ClientConnectorError as exc:
            raise CannotConnectError(str(exc)) from exc
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise CannotConnectError(str(exc)) from exc

        # Confirmed field name is "token"; fallbacks kept for safety
        self._token = (
            data.get("token")
            or data.get("Token")
            or data.get("access_token")
            or data.get("accessToken")
        )
        if not self._token:
            raise InvalidAuthError(
                f"No token found in login response. Keys present: {list(data.keys())}"
            )

        _LOGGER.debug("Authentication successful")

    # ── Account / meter discovery ─────────────────────────────────────────────

    async def _get_account(self) -> dict[str, Any]:
        """Fetch account info and return it."""
        data = await self._get(ACCOUNT_PATH)
        # The account id may be nested; try common shapes
        if isinstance(data, list):
            data = data[0]
        self._account_id = str(
            data.get("municipalId")
            or data.get("accountNumber")
            or data.get("id")
            or ""
        )
        return data

    async def _get_meters(self) -> list[dict[str, Any]]:
        """Return the list of meters for this account."""
        # Confirmed response: plain array of meter objects
        data = await self._get(METERS_PATH)
        if isinstance(data, list):
            return data
        # Defensive: handle unexpected envelope wrapping
        if isinstance(data, dict):
            return (
                data.get("meters") or data.get("data") or data.get("items") or [data]
            )
        return []

    async def get_account_and_meter(self) -> dict[str, Any]:
        """
        Discover the primary account + meter and return combined metadata.
        Caches account_id and meter_id for subsequent calls.
        """
        if not self._token:
            await self.authenticate()

        account = await self._get_account()
        meters = await self._get_meters()
        if not meters:
            raise ApiError("No meters found for this account")

        # Use the first meter by default
        meter = meters[0]
        self._meter_id = str(
            meter.get("meterCount")
            or meter.get("meterSn")
            or meter.get("id")
            or ""
        )

        return {
            "account": account,
            "meters": meters,
            "primary_meter_id": self._meter_id,
        }

    # ── Consumption data ──────────────────────────────────────────────────────

    async def get_consumption(
        self,
        interval: str = "daily",
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> dict[str, Any]:
        """
        Fetch consumption data.

        Confirmed URL pattern from DevTools:
          /consumption/{interval}/{meterCount}/{startDate}/{endDate}
          e.g. /consumption/hourly/6379/2026-06-05/2026-06-05

        interval: "hourly" | "daily" | "monthly"
        meterCount is the numeric meter identifier from the /consumer/meters response.
        """
        if not self._token:
            await self.authenticate()
        if not self._meter_id:
            await self.get_account_and_meter()

        if end_date is None:
            end_date = self._local_today()
        if start_date is None:
            start_date = end_date - timedelta(days=32)

        path = (
            f"{CONSUMPTION_PATH}/{interval}/{self._meter_id}"
            f"/{start_date.isoformat()}/{end_date.isoformat()}"
        )
        local_today = self._local_today()  # always actual today, not the window end
        raw = await self._get(path)
        return self._normalise_consumption(raw, interval, local_today=local_today)

    def _normalise_consumption(self, raw: Any, interval: str, local_today: date | None = None) -> dict[str, Any]:
        """
        Normalise the confirmed API response shape into HA-friendly aggregates.

        Confirmed response: a JSON array of objects, each with:
          dateTime  — ISO 8601 timestamp, e.g. "2026-06-05T14:00:00"
          cons      — consumption in gallons (float, may have floating-point noise)

        Returns:
          today_gallons     — sum of all readings for today (hourly) or
                              last reading value (daily)
          yesterday_gallons — previous day's total
          week_gallons      — rolling 7-day sum
          month_gallons     — sum of all readings in the fetched window
          readings          — normalised list of {"date": str, "value": float}
        """
        # Response is a flat array — no envelope to unwrap
        if isinstance(raw, list):
            readings_raw = raw
        elif isinstance(raw, dict):
            # Defensive: handle unexpected envelope wrapping
            readings_raw = (
                raw.get("data") or raw.get("items") or raw.get("readings") or []
            )
        else:
            readings_raw = []

        # Parse into a clean list, sorted by dateTime ascending
        readings: list[dict[str, Any]] = []
        for r in readings_raw:
            if not isinstance(r, dict):
                continue
            dt = r.get("consDate") or r.get("dateTime") or r.get("date") or r.get("timestamp") or ""
            if interval == "hourly":
                # Hourly rows need the time of day, which dateTime carries
                dt = r.get("dateTime") or dt
            # cons is the confirmed field name; round to 2dp to remove float noise
            val = round(float(r.get("cons") or r.get("value") or r.get("usage") or 0), 2)
            readings.append({"date": str(dt), "value": val})

        readings.sort(key=lambda r: r["date"])

        if not readings:
            return {
                "today_gallons": 0.0,
                "yesterday_gallons": 0.0,
                "week_gallons": 0.0,
                "month_gallons": 0.0,
                "interval": interval,
                "readings": [],
            }

        today_str = (local_today or self._local_today()).isoformat()
        yesterday_str = ((local_today or self._local_today()) - timedelta(days=1)).isoformat()

        if interval == "hourly":
            # Hourly: sum all readings whose dateTime starts with today's date
            today_total = sum(
                r["value"] for r in readings if r["date"].startswith(today_str)
            )
            yesterday_total = sum(
                r["value"] for r in readings if r["date"].startswith(yesterday_str)
            )
        else:
            # Daily: match readings by date string so UTC clock skew doesn't
            # cause us to pick the wrong day's reading.
            today_readings = [r for r in readings if r["date"].startswith(today_str)]
            yesterday_readings = [r for r in readings if r["date"].startswith(yesterday_str)]
            today_total = today_readings[0]["value"] if today_readings else 0.0
            yesterday_total = yesterday_readings[0]["value"] if yesterday_readings else 0.0

        # Week: sum the 7 most recent COMPLETE days (exclude today's partial)
        complete = [r for r in readings if not r["date"].startswith(today_str)]
        week_total = sum(r["value"] for r in complete[-7:])
        # Month: sum complete days only to avoid partial-day inflation
        month_total = sum(r["value"] for r in complete)

        return {
            "today_gallons": round(today_total, 2),
            "yesterday_gallons": round(yesterday_total, 2),
            "week_gallons": round(week_total, 2),
            "month_gallons": round(month_total, 2),
            "interval": interval,
            "readings": readings,
        }

    def latest_hour_usage(
        self, readings: list[dict[str, Any]], now: datetime | None = None
    ) -> tuple[float | None, str | None]:
        """
        Return (gallons, hour start) for the newest hour reported so far today.

        The portal publishes hourly readings late, so the hour in progress is
        often missing; the hour start says which hour the value belongs to.
        Timestamps are naive local time. Hours that have not started yet are
        ignored in case the portal pads the day with zeros. Returns
        (None, None) when nothing has been reported today.
        """
        local_now = (now or self._local_now()).replace(tzinfo=None)
        hours: dict[datetime, float] = {}
        for r in readings:
            if len(r["date"]) <= 10:  # date only, hour unknown
                continue
            try:
                ts = datetime.fromisoformat(r["date"]).replace(tzinfo=None)
            except ValueError:
                continue
            if ts > local_now or ts.date() != local_now.date():
                continue
            hour = ts.replace(minute=0, second=0, microsecond=0)
            hours[hour] = hours.get(hour, 0.0) + r["value"]

        if not hours:
            return None, None
        latest = max(hours)
        return round(hours[latest], 2), latest.isoformat()

    # ── HTTP helper ───────────────────────────────────────────────────────────

    async def _get(self, path: str) -> Any:
        url = f"{self._base_url}{path}" if path.startswith("/") else path
        headers = {}
        if self._token:
            headers["x-access-token"] = self._token

        try:
            async with self._session.get(
                url,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status == 401:
                    # Token expired — re-auth once and retry
                    _LOGGER.debug("Token expired, re-authenticating")
                    await self.authenticate()
                    headers["x-access-token"] = self._token
                    async with self._session.get(
                        url,
                        headers=headers,
                        timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
                    ) as resp2:
                        resp2.raise_for_status()
                        return await resp2.json(content_type=None)
                resp.raise_for_status()
                return await resp.json(content_type=None)
        except aiohttp.ClientConnectorError as exc:
            raise CannotConnectError(str(exc)) from exc
        except aiohttp.ClientResponseError as exc:
            raise ApiError(f"HTTP {exc.status} for {url}") from exc
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise CannotConnectError(str(exc)) from exc

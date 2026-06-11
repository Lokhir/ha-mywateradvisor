"""My Water Advisor integration for Home Assistant."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

import voluptuous as vol

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMetaData,
)
try:
    from homeassistant.components.recorder.models import StatisticMeanType
    _MEAN_TYPE_NONE = StatisticMeanType.NONE
except ImportError:
    _MEAN_TYPE_NONE = None  # type: ignore[assignment]
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform, UnitOfVolume
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
import homeassistant.helpers.config_validation as cv

from .api import (
    CannotConnectError,
    InvalidAuthError,
    MyWaterAdvisorApiClient,
)
from .const import (
    CONF_BASE_URL,
    DEFAULT_BASE_URL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR]

# The statistic ID used for the Energy Dashboard
# Format: <domain>:<unique_id>
STAT_ID_DAILY = f"{DOMAIN}:water_usage_daily"
STAT_NAME_DAILY = "Water Usage Daily"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up My Water Advisor from a config entry."""
    session = async_get_clientsession(hass)
    client = MyWaterAdvisorApiClient(
        email=entry.data[CONF_EMAIL],
        password=entry.data[CONF_PASSWORD],
        session=session,
        base_url=entry.data.get(CONF_BASE_URL, DEFAULT_BASE_URL),
        timezone=hass.config.time_zone,
    )

    coordinator = MyWaterAdvisorCoordinator(hass, client)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Register services
    _register_services(hass, coordinator)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok


def _register_services(
    hass: HomeAssistant, coordinator: "MyWaterAdvisorCoordinator"
) -> None:
    """Register integration services."""

    async def handle_populate_past_usage(call: ServiceCall) -> None:
        """
        Fetch historical daily usage from the portal and write it into
        HA's statistics database so the Energy Dashboard shows correct history.

        Service parameters:
          start_date (optional): ISO date string "YYYY-MM-DD". Defaults to 365 days ago.
          end_date   (optional): ISO date string "YYYY-MM-DD". Defaults to yesterday.
          clear_existing (optional): bool. If true, existing stats in the range are
                                     overwritten. Default false.
        """
        start_str = call.data.get("start_date")
        end_str = call.data.get("end_date")
        clear_existing = call.data.get("clear_existing", False)

        local_tz = coordinator.client._timezone
        try:
            import zoneinfo
            tz = zoneinfo.ZoneInfo(str(local_tz)) if local_tz else timezone.utc
        except Exception:
            tz = timezone.utc

        today = datetime.now(tz).date()

        start_date = (
            date.fromisoformat(start_str) if start_str else today - timedelta(days=365)
        )
        end_date = (
            date.fromisoformat(end_str) if end_str else today - timedelta(days=1)
        )

        _LOGGER.info(
            "Populating past water usage from %s to %s", start_date, end_date
        )

        # Fetch in 90-day chunks to avoid huge API responses
        chunk_start = start_date
        all_readings: list[dict[str, Any]] = []

        while chunk_start <= end_date:
            chunk_end = min(chunk_start + timedelta(days=89), end_date)
            try:
                result = await coordinator.client.get_consumption(
                    interval="daily",
                    start_date=chunk_start,
                    end_date=chunk_end,
                )
                all_readings.extend(result.get("readings", []))
            except Exception as exc:  # noqa: BLE001
                _LOGGER.error(
                    "Failed to fetch chunk %s–%s: %s", chunk_start, chunk_end, exc
                )
            chunk_start = chunk_end + timedelta(days=1)

        if not all_readings:
            _LOGGER.warning("No readings returned for the requested date range")
            return

        # Deduplicate by date (keep last occurrence)
        seen: dict[str, float] = {}
        for r in all_readings:
            day = r["date"][:10]  # "YYYY-MM-DD"
            seen[day] = r["value"]

        # Build StatisticData list — one entry per day, timestamped at
        # midnight local time (converted to UTC), using sum= for cumulative total
        # which is what the Energy Dashboard requires.
        #
        # We need a running cumulative sum so HA can compute daily deltas.
        # If clear_existing=False, we start from the last known statistic sum.
        last_sum = 0.0
        if not clear_existing:
            last_stats = await get_instance(hass).async_add_executor_job(
                get_last_statistics, hass, 1, STAT_ID_DAILY, True, {"sum"}
            )
            if last_stats and STAT_ID_DAILY in last_stats:
                last_sum = last_stats[STAT_ID_DAILY][0].get("sum") or 0.0
                _LOGGER.debug("Continuing from existing sum: %.2f gal", last_sum)

        statistics: list[StatisticData] = []
        running_sum = last_sum

        for day_str in sorted(seen.keys()):
            if not day_str or len(day_str) < 10:
                _LOGGER.warning("Skipping reading with invalid date: %r", day_str)
                continue

            value = seen[day_str]
            running_sum += value

            # Timestamp = midnight local time as UTC-aware datetime
            try:
                naive_midnight = datetime.fromisoformat(f"{day_str}T00:00:00")
                local_midnight = naive_midnight.replace(tzinfo=tz)
                utc_midnight = local_midnight.astimezone(timezone.utc)
            except Exception:
                _LOGGER.warning("Skipping reading with unparseable date: %r", day_str)
                running_sum -= value  # undo the addition above
                continue

            statistics.append(
                StatisticData(
                    start=utc_midnight,
                    sum=round(running_sum, 2),
                    state=round(value, 2),
                )
            )

        meta_kwargs = dict(
            has_mean=False,
            has_sum=True,
            name=STAT_NAME_DAILY,
            source=DOMAIN,
            statistic_id=STAT_ID_DAILY,
            unit_of_measurement=UnitOfVolume.GALLONS,
        )
        if _MEAN_TYPE_NONE is not None:
            meta_kwargs["mean_type"] = _MEAN_TYPE_NONE
        metadata = StatisticMetaData(**meta_kwargs)

        async_add_external_statistics(hass, metadata, statistics)
        _LOGGER.info(
            "Imported %d days of water usage into statistics (%s to %s)",
            len(statistics),
            start_date,
            end_date,
        )

    hass.services.async_register(
        DOMAIN,
        "populate_past_usage",
        handle_populate_past_usage,
        schema=vol.Schema(
            {
                vol.Optional("start_date"): cv.string,
                vol.Optional("end_date"): cv.string,
                vol.Optional("clear_existing"): cv.boolean,
            }
        ),
    )

    async def handle_refresh_statistics(call: ServiceCall) -> None:
        """Push the latest coordinator data into statistics (called automatically
        after each coordinator refresh, but also available as a manual service)."""
        await coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN,
        "refresh_statistics",
        handle_refresh_statistics,
    )


class MyWaterAdvisorCoordinator(DataUpdateCoordinator):
    """Coordinator that polls the Harmony Encore MDM API."""

    def __init__(self, hass: HomeAssistant, client: MyWaterAdvisorApiClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )
        self.client = client
        self.meter_info: dict | None = None

    async def _async_update_data(self) -> dict:
        """Fetch the latest daily and hourly consumption data, then push to statistics."""
        try:
            if self.meter_info is None:
                self.meter_info = await self.client.get_account_and_meter()

            # Daily data: last 32 days
            daily = await self.client.get_consumption(interval="daily")

            # Hourly data: today only
            hourly = await self.client.get_consumption(
                interval="hourly",
                start_date=self.client._local_today(),
                end_date=self.client._local_today(),
            )

            data = {
                **daily,
                "current_hour_gallons": hourly["today_gallons"],
                "hourly_readings": hourly["readings"],
                "meter_info": self.meter_info,
            }

            # Push daily readings into the statistics database so the
            # Energy Dashboard gets correct per-day breakdowns
            await self._push_statistics(daily.get("readings", []))

            return data

        except InvalidAuthError as exc:
            raise ConfigEntryAuthFailed(str(exc)) from exc
        except CannotConnectError as exc:
            raise UpdateFailed(f"Cannot connect to My Water Advisor: {exc}") from exc
        except Exception as exc:  # noqa: BLE001
            raise UpdateFailed(f"Unexpected error: {exc}") from exc

    async def _push_statistics(self, readings: list[dict]) -> None:
        """Write daily readings into HA's long-term statistics database."""
        if not readings:
            return

        import zoneinfo
        local_tz_str = self.client._timezone
        try:
            tz = zoneinfo.ZoneInfo(str(local_tz_str)) if local_tz_str else timezone.utc
        except Exception:
            tz = timezone.utc

        today_str = self.client._local_today().isoformat()

        # Get the last known sum so we can continue from where we left off
        last_stats = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, STAT_ID_DAILY, True, {"sum"}
        )
        last_sum = 0.0
        last_start: datetime | None = None
        if last_stats and STAT_ID_DAILY in last_stats:
            last_sum = last_stats[STAT_ID_DAILY][0].get("sum") or 0.0
            last_start_ts = last_stats[STAT_ID_DAILY][0].get("start")
            if last_start_ts:
                last_start = datetime.fromtimestamp(last_start_ts, tz=timezone.utc)

        statistics: list[StatisticData] = []
        running_sum = last_sum

        for r in sorted(readings, key=lambda x: x["date"]):
            day_str = r["date"][:10]

            if not day_str or len(day_str) < 10:
                continue

            # Skip today's partial data and skip days we've already recorded
            if day_str == today_str:
                continue

            try:
                naive_midnight = datetime.fromisoformat(f"{day_str}T00:00:00")
                utc_midnight = naive_midnight.replace(tzinfo=tz).astimezone(timezone.utc)
            except Exception:
                continue

            # Skip if this day is already in the database
            if last_start and utc_midnight <= last_start:
                continue

            running_sum += r["value"]
            statistics.append(
                StatisticData(
                    start=utc_midnight,
                    sum=round(running_sum, 2),
                    state=round(r["value"], 2),
                )
            )

        if not statistics:
            return

        meta_kwargs = dict(
            has_mean=False,
            has_sum=True,
            name=STAT_NAME_DAILY,
            source=DOMAIN,
            statistic_id=STAT_ID_DAILY,
            unit_of_measurement=UnitOfVolume.GALLONS,
        )
        if _MEAN_TYPE_NONE is not None:
            meta_kwargs["mean_type"] = _MEAN_TYPE_NONE
        metadata = StatisticMetaData(**meta_kwargs)

        async_add_external_statistics(self.hass, metadata, statistics)
        _LOGGER.debug("Pushed %d new daily statistics entries", len(statistics))

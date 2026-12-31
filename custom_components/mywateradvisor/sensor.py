"""Sensor platform for My Water Advisor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import MyWaterAdvisorCoordinator
from .const import (
    DATA_CURRENT_HOUR,
    DATA_CURRENT_HOUR_START,
    DATA_MONTH,
    DATA_TODAY,
    DATA_WEEK,
    DATA_YESTERDAY,
    DOMAIN,
    MANUFACTURER,
    MODEL,
)


@dataclass(frozen=True)
class WaterSensorEntityDescription(SensorEntityDescription):
    """Extends SensorEntityDescription with a data key."""

    data_key: str = ""


SENSORS: tuple[WaterSensorEntityDescription, ...] = (
    WaterSensorEntityDescription(
        key="water_current_hour",
        name="Water usage current hour",
        data_key=DATA_CURRENT_HOUR,
        native_unit_of_measurement=UnitOfVolume.GALLONS,
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:water-clock",
    ),
    WaterSensorEntityDescription(
        key="water_today",
        name="Water usage today",
        data_key=DATA_TODAY,
        native_unit_of_measurement=UnitOfVolume.GALLONS,
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:water",
    ),
    WaterSensorEntityDescription(
        key="water_yesterday",
        name="Water usage yesterday",
        data_key=DATA_YESTERDAY,
        native_unit_of_measurement=UnitOfVolume.GALLONS,
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:water-outline",
    ),
    WaterSensorEntityDescription(
        key="water_week",
        name="Water usage this week",
        data_key=DATA_WEEK,
        native_unit_of_measurement=UnitOfVolume.GALLONS,
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL,
        icon="mdi:calendar-week",
    ),
    WaterSensorEntityDescription(
        key="water_month",
        name="Water usage this month",
        data_key=DATA_MONTH,
        native_unit_of_measurement=UnitOfVolume.GALLONS,
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:calendar-month",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up My Water Advisor sensors from a config entry."""
    coordinator: MyWaterAdvisorCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        MyWaterAdvisorSensor(coordinator, description, entry)
        for description in SENSORS
    )


class MyWaterAdvisorSensor(CoordinatorEntity[MyWaterAdvisorCoordinator], SensorEntity):
    """A sensor that reports water consumption from My Water Advisor."""

    entity_description: WaterSensorEntityDescription

    def __init__(
        self,
        coordinator: MyWaterAdvisorCoordinator,
        description: WaterSensorEntityDescription,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        meter_id = (
            coordinator.meter_info.get("primary_meter_id", entry.entry_id)
            if coordinator.meter_info
            else entry.entry_id
        )
        self._attr_unique_id = f"{meter_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, meter_id)},
            name="My Water Advisor",
            manufacturer=MANUFACTURER,
            model=MODEL,
            configuration_url="https://mywateradvisor2.com",
        )

    @property
    def native_value(self) -> float | None:
        """Return the sensor value."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get(self.entity_description.data_key)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra attributes with raw readings for relevant sensors."""
        attrs: dict[str, Any] = {}
        if self.coordinator.data is None:
            return attrs

        if self.entity_description.key == "water_month":
            readings = self.coordinator.data.get("readings", [])
            attrs["recent_daily_readings"] = readings[-7:] if readings else []

        if self.entity_description.key == "water_current_hour":
            attrs["hour_start"] = self.coordinator.data.get(DATA_CURRENT_HOUR_START)
            attrs["hourly_readings_today"] = self.coordinator.data.get(
                "hourly_readings", []
            )

        return attrs

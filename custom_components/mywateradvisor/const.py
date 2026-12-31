"""Constants for the My Water Advisor integration."""

DOMAIN = "mywateradvisor"
MANUFACTURER = "Master Meter / Harmony Encore MDM"
MODEL = "My Water Advisor"

# Config entry keys
CONF_BASE_URL = "base_url"
DEFAULT_BASE_URL = "https://customerportal-api.harmonyencoremdm.com"

# Update interval (seconds) — poll hourly so hourly sensors stay current
DEFAULT_SCAN_INTERVAL = 3600  # every 1 hour

# Coordinator data keys
DATA_TODAY = "today_gallons"
DATA_YESTERDAY = "yesterday_gallons"
DATA_WEEK = "week_gallons"
DATA_MONTH = "month_gallons"
DATA_CURRENT_HOUR = "current_hour_gallons"
DATA_CURRENT_HOUR_START = "current_hour_start"
DATA_HOURLY_READINGS = "hourly_readings"
DATA_READINGS = "readings"
DATA_METER_ID = "primary_meter_id"
DATA_ACCOUNT = "account"

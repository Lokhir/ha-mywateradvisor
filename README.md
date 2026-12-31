# My Water Advisor — Home Assistant Integration

A custom HACS integration that pulls water consumption data from the **My Water Advisor** customer portal (powered by Master Meter's **Harmony Encore MDM** platform) into Home Assistant, with full Energy Dashboard support and historical data import.

---

## Features

- **5 sensors** tracking current hour, today, yesterday, this week, and this month usage
- **Energy Dashboard compatible** via a long-term statistics entry that automatically updates
- **Historical import** service to backfill past usage data
- **Hourly polling** aligned with portal data refresh cycles
- Automatic token re-authentication

---

## Prerequisites

- A My Water Advisor account at [mywateradvisor2.com](https://mywateradvisor2.com)
- Your utility must use the **Harmony Encore MDM** backend at `customerportal-api.harmonyencoremdm.com`
- [HACS](https://hacs.xyz/) installed in Home Assistant

---

## Installation

### Option 1 — HACS (recommended)

1. Open **HACS → Integrations → ⋮ → Custom repositories**
2. Add `https://github.com/Lokhir/ha-mywateradvisor` as an **Integration**
3. Find **My Water Advisor** in HACS and click **Download**
4. Restart Home Assistant

### Option 2 — Manual

1. Copy the `custom_components/mywateradvisor/` folder into your HA `config/custom_components/` directory
2. Restart Home Assistant

---

## Setup

1. Go to **Settings → Devices & Services → Add Integration**
2. Search for **My Water Advisor**
3. Enter your My Water Advisor email, password, and confirm the API base URL (`https://customerportal-api.harmonyencoremdm.com`)
4. Click **Submit** — the integration will verify your credentials and discover your meter

---

## Sensors

| Entity | Description | Notes |
|---|---|---|
| `sensor.water_usage_current_hour` | Gallons used in the most recent hour the portal has reported today | `hour_start` attribute shows which hour; `unknown` until the first reading of the day arrives. Also includes `hourly_readings_today` |
| `sensor.water_usage_today` | Gallons used today (complete days) | Derived from daily API data |
| `sensor.water_usage_yesterday` | Gallons used yesterday | |
| `sensor.water_usage_this_week` | Rolling 7-day total (complete days) | |
| `sensor.water_usage_this_month` | Rolling 32-day total (complete days) | |

> Portal data typically updates twice daily around noon and midnight. Readings reflect the last completed day — today's partial usage will not appear until the following day.

---

## Energy Dashboard Setup

This integration writes daily usage into Home Assistant's **long-term statistics database** automatically on every poll. The statistic ID is `mywateradvisor:water_usage_daily`.

### First-time setup

1. Go to **Settings → Dashboards → Energy → Water consumption → Add water source**
2. Search for **Water Usage Daily** — select the entry with the graph icon (not a sensor entity)
3. Click **Save**

The dashboard will populate with data going back to your first poll or first historical import.

### Importing historical data

To backfill data before the integration was installed, use the `mywateradvisor.populate_past_usage` action:

1. Go to **Developer Tools → Actions**
2. Search for `mywateradvisor.populate_past_usage`
3. Set your desired date range and call the action:

```yaml
action: mywateradvisor.populate_past_usage
data:
  start_date: "2026-01-01"
  end_date: "2026-06-09"
  clear_existing: true
```

| Parameter | Required | Description |
|---|---|---|
| `start_date` | No | First date to import (YYYY-MM-DD). Defaults to 365 days ago |
| `end_date` | No | Last date to import (YYYY-MM-DD). Defaults to yesterday |
| `clear_existing` | No | Set `true` for a clean first import. Set `false` (default) to append new days only |

> Use `clear_existing: true` the first time you import. For subsequent top-ups use `false` so the cumulative sum continues from where it left off.

### Refreshing manually

To force an immediate data refresh outside the normal hourly poll:

```yaml
action: mywateradvisor.refresh_statistics
```

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Cannot connect" error | Verify the API base URL matches your portal's backend |
| "Invalid auth" error | Check credentials at mywateradvisor2.com; ensure you can log in via browser |
| Sensors show `unknown` after setup | Check HA logs for API errors; the meter discovery may have failed |
| Energy Dashboard shows negative value on first day | A phantom prior statistic sum exists in the database — this only affects the first imported day and can be ignored; all subsequent days will be correct |
| Integration disappears after HA update | Re-add it via Settings → Devices & Services |

### Enable debug logging

Add to `configuration.yaml`:

```yaml
logger:
  default: warning
  logs:
    custom_components.mywateradvisor: debug
```

---

## How it works

1. On each hourly poll the coordinator authenticates with `POST /consumer/login`, fetches account info from `GET /consumer/me`, meter info from `GET /consumer/meters`, then retrieves daily consumption from `GET /consumption/daily/{meterCount}/{startDate}/{endDate}` and hourly from `GET /consumption/hourly/{meterCount}/{today}/{today}`
2. Daily readings (complete days only, excluding today's partial data) are written into HA's long-term statistics via `async_add_external_statistics`
3. The Energy Dashboard reads from `mywateradvisor:water_usage_daily` and computes per-day usage from the cumulative sum column

---

## Disclaimer

This integration is not affiliated with or endorsed by Master Meter, Inc. or any water utility.
Use it for personal home automation only and review your portal's Terms of Service before automating login access.

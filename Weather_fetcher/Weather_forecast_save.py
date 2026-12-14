"""
Weather forecast fetcher for HomeMPC (recreation of the original Weather_forecast_save.py).

Downloads the Open-Meteo weather forecast for the house location and saves it as a
parquet file (settings.WEATHER_FILE), which PV_forecast.py reads. The column names are
exactly the Open-Meteo variable names that PV_forecast.py uses.

Usage (from the repository root, with the project venv):
    .venv/bin/python "Weather_fetcher/Weather_forecast_save.py" --once   # fetch once and exit
    .venv/bin/python "Weather_fetcher/Weather_forecast_save.py"          # run now, then every 15 min

Configuration (see .env.example):
    HOMEMPC_LAT / HOMEMPC_LON   location; if not set, LAT / LON from the house config.json
    HOMEMPC_WEATHER_FILE        output parquet file
    HOMEMPC_WEATHER_MODEL       Open-Meteo model; default "icon_seamless" (DWD ICON, as the original author used)
    WEATHER_RESOLUTION          "minutely_15" (default) or "hourly"
    WEATHER_PAST_DAYS / WEATHER_FORECAST_DAYS   default 1 / 2
    OPEN_METEO_URL              default https://api.open-meteo.com/v1/forecast

Note: Open-Meteo provides model forecasts, not measurements.
"""
import argparse
import json
import sys
import time
from pathlib import Path
import pandas as pd

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Continuous MPC"))
import settings  # noqa: E402

VARIABLES = [
    "shortwave_radiation",        # GHI, W/m2
    "direct_normal_irradiance",   # DNI, W/m2
    "diffuse_radiation",          # DHI, W/m2
    "temperature_2m",             # deg C
    "wind_speed_10m",             # km/h (PV_forecast.py divides by 3.6)
]
STEPS_PER_DAY = {"minutely_15": 96, "hourly": 24}


def get_location():
    """Latitude/longitude from HOMEMPC_LAT/HOMEMPC_LON, otherwise from the house config.json."""
    if settings.LATITUDE and settings.LONGITUDE:
        return float(settings.LATITUDE), float(settings.LONGITUDE)
    if settings.CONFIG_FILE.exists():
        with open(settings.CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return float(cfg["LAT"]), float(cfg["LON"])
    raise RuntimeError(
        f"No location configured. Set HOMEMPC_LAT and HOMEMPC_LON in .env, "
        f"or provide {settings.CONFIG_FILE} with keys 'LAT' and 'LON'."
    )


def fetch_forecast(lat, lon, retries=4):
    """Request the forecast from Open-Meteo, retrying with backoff on network/server errors."""
    resolution = settings.WEATHER_RESOLUTION
    if resolution not in STEPS_PER_DAY:
        raise ValueError(f"WEATHER_RESOLUTION must be 'minutely_15' or 'hourly', got '{resolution}'")
    params = {
        "latitude": lat,
        "longitude": lon,
        resolution: ",".join(VARIABLES),
        "timezone": "GMT",  # request UTC to avoid daylight-saving ambiguity; converted below
        "past_days": settings.WEATHER_PAST_DAYS,
        "forecast_days": settings.WEATHER_FORECAST_DAYS,
    }
    if settings.WEATHER_MODEL and settings.WEATHER_MODEL != "best_match":
        params["models"] = settings.WEATHER_MODEL

    for attempt in range(retries + 1):
        try:
            r = requests.get(settings.OPEN_METEO_URL, params=params, timeout=30)
            if r.status_code >= 500 or r.status_code == 429:
                raise requests.HTTPError(f"HTTP {r.status_code}: {r.text[:200]}")
            r.raise_for_status()  # 4xx (bad request) is not retried
            return r.json(), resolution
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:
            if isinstance(e, requests.HTTPError) and e.response is not None and 400 <= e.response.status_code < 500 \
                    and e.response.status_code != 429:
                raise
            if attempt == retries:
                raise
            wait = 10 * 2 ** attempt
            print(f"Open-Meteo request failed ({e}). Retrying in {wait} s...")
            time.sleep(wait)


def to_dataframe(data, resolution):
    """Convert the Open-Meteo JSON to a DataFrame with a tz-aware index in settings.TIMEZONE."""
    block = data[resolution]
    df = pd.DataFrame(block)
    index = pd.to_datetime(df.pop("time"), utc=True).dt.tz_convert(settings.TIMEZONE)
    df.index = pd.DatetimeIndex(index, name="time")
    df = df[VARIABLES].astype(float).sort_index()

    # Sanity checks
    expected = STEPS_PER_DAY[resolution] * (settings.WEATHER_PAST_DAYS + settings.WEATHER_FORECAST_DAYS)
    if df.empty:
        raise ValueError("Open-Meteo returned no data.")
    all_nan = [c for c in df.columns if df[c].isna().all()]
    if all_nan:
        raise ValueError(f"Open-Meteo returned only missing values for: {all_nan}")
    if len(df) != expected:
        print(f"Warning: got {len(df)} rows, expected {expected}.")
    if not df.index.is_unique:
        raise ValueError("Duplicate timestamps in Open-Meteo data.")
    return df


def save_atomic(df, path):
    """Write to a temporary file, then rename, so readers never see a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    df.to_parquet(tmp)
    tmp.replace(path)


def run_once():
    lat, lon = get_location()
    data, resolution = fetch_forecast(lat, lon)
    df = to_dataframe(data, resolution)
    save_atomic(df, settings.WEATHER_FILE)
    n_missing = int(df.isna().sum().sum())
    print(
        f"[{pd.Timestamp.now(tz=settings.TIMEZONE):%Y-%m-%d %H:%M:%S}] Weather forecast saved to {settings.WEATHER_FILE}\n"
        f"  model: {settings.WEATHER_MODEL or 'best_match'}, resolution: {resolution}, rows: {len(df)}, "
        f"range: {df.index.min()} -> {df.index.max()}, missing values: {n_missing}"
    )
    return df


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fetch the Open-Meteo weather forecast for HomeMPC.")
    parser.add_argument("--once", action="store_true", help="fetch once and exit (default: run every 15 min)")
    args = parser.parse_args()

    if args.once:
        run_once()
        df = pd.read_parquet("Weather_fetcher/Weather_data/weather_df_cached.parquet")
        print(df.head())
        print(df.dtypes)
    else:
        from apscheduler.schedulers.blocking import BlockingScheduler

        def job():
            try:
                run_once()
            except Exception as e:  # keep the scheduler alive; the previous file stays in place
                print(f"Weather fetch failed: {e}")

        job()  # immediate run at start
        scheduler = BlockingScheduler(timezone=settings.TIMEZONE)
        scheduler.add_job(job, "cron", minute="2,17,32,47", id="Weather_job",
                          max_instances=1, coalesce=True, misfire_grace_time=60)


        scheduler.start()

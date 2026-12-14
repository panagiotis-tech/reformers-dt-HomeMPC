"""
Central configuration for HomeMPC.

All file paths, external service URLs and site settings live here instead of
being hardcoded in the scripts. Values come from environment variables, which
can be set in a `.env` file at the repository root (see `.env.example`).

Relative paths in environment variables are resolved against the repository
root; absolute paths are used as-is.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

MPC_DIR = Path(__file__).resolve().parent          # .../Continuous MPC
REPO_ROOT = MPC_DIR.parent                          # repository root

# Load .env from the repository root (does not override variables already set in the environment).
load_dotenv(REPO_ROOT / ".env", override=False)


def _path(env_name, default=None):
    """Read a path from an environment variable; relative paths are taken from the repo root."""
    value = os.environ.get(env_name, "").strip()
    if not value:
        return Path(default) if default is not None else None
    p = Path(value).expanduser()
    return p if p.is_absolute() else (REPO_ROOT / p)


def _str(env_name, default=None):
    value = os.environ.get(env_name, "").strip()
    return value if value else default


def require(value, env_name):
    """Return value, or stop with a clear message if a required setting is missing."""
    if value is None:
        raise RuntimeError(
            f"Setting '{env_name}' is not set. Add it to the .env file in the repository root "
            f"(see .env.example) or set it as an environment variable."
        )
    return value


# --- Site settings ---------------------------------------------------------
TIMEZONE = _str("HOMEMPC_TIMEZONE", "Europe/Brussels")
try:
    from zoneinfo import ZoneInfo
    ZoneInfo(TIMEZONE)
except Exception:
    raise RuntimeError(
        f"HOMEMPC_TIMEZONE='{TIMEZONE}' is not a valid IANA time zone name "
        f"(use e.g. 'Europe/Amsterdam' or 'Europe/Brussels')."
    ) from None
COUNTRY_CODE = _str("ENTSOE_COUNTRY_CODE", "BE")

# --- Folders written by HomeMPC itself (defaults inside "Continuous MPC") --
DATA_DIR = _path("HOMEMPC_DATA_DIR", MPC_DIR / "Data")
MODELS_DIR = _path("HOMEMPC_MODELS_DIR", MPC_DIR / "Models")
LOAD_MODEL_DIR = MODELS_DIR / "Load"
MPC_OUTPUT_DIR = _path("HOMEMPC_OUTPUT_DIR", MPC_DIR / "MPC_outputs")

# Day-ahead price caches (written by ENTSOE_single_run.py / ENTSOE_extend.py)
DA_PRICES_DIR = DATA_DIR / "DA Prices"
DA_PRICES_CACHE = DA_PRICES_DIR / "DA_prices_cache.parquet"
DA_PRICES_CACHE_EXTENDED = DA_PRICES_DIR / "DA_prices_cache_extended.parquet"

# Battery state of charge files
SOC_CARRYOVER_FILE = DATA_DIR / "SOC_carryover.parquet"
SOC_HISTORY_FILE = DATA_DIR / "Rolling" / "SOC_data.parquet"

# --- Inputs produced elsewhere -------------------------------------------
# House configuration (JSON with keys: house_id, LAT, LON)
CONFIG_FILE = _path("HOMEMPC_CONFIG_FILE", MPC_DIR / "config" / "config.json")

# Measured inverter/meter data. No default: must be provided.
RT_ALL_FILE = _path("HOMEMPC_RT_ALL_FILE")            # e.g. .../inverter_logs_parquet/rt_all_2.parquet
INVERTER_LOG_DIR = _path("HOMEMPC_INVERTER_LOG_DIR")  # folder with rt_<YYYY-MM-DD>.jsonl files

# PV random-forest correction model folder (contains rf_model_PV_<house_id>.joblib)
PV_MODEL_DIR = _path("HOMEMPC_PV_MODEL_DIR", REPO_ROOT / "PV forecasting" / "Together" / "Model Save")

# Weather forecast cache produced by the weather fetcher service
WEATHER_FILE = _path(
    "HOMEMPC_WEATHER_FILE",
    REPO_ROOT / "Weather_fetcher" / "Weather_data" / "weather_df_cached.parquet",
)

# --- External services ----------------------------------------------------
PRICE_FORECAST_URL = _str("PRICE_FORECAST_URL", "http://localhost:8000").rstrip("/")

# Weather forecast (Open-Meteo), used by "Weather_fetcher/Weather_forecast_save.py".
# Location: HOMEMPC_LAT / HOMEMPC_LON if set, otherwise LAT / LON from CONFIG_FILE.
OPEN_METEO_URL = _str("OPEN_METEO_URL", "https://api.open-meteo.com/v1/forecast")
LATITUDE = _str("HOMEMPC_LAT")
LONGITUDE = _str("HOMEMPC_LON")
WEATHER_MODEL = _str("HOMEMPC_WEATHER_MODEL", "icon_seamless")     # DWD ICON, as used by the original author; "best_match" = Open-Meteo default
WEATHER_RESOLUTION = _str("WEATHER_RESOLUTION", "minutely_15")   # "minutely_15" or "hourly"
WEATHER_PAST_DAYS = int(_str("WEATHER_PAST_DAYS", "1"))
WEATHER_FORECAST_DAYS = int(_str("WEATHER_FORECAST_DAYS", "2"))


def entsoe_api_key():
    """ENTSO-E API key from ENTSOE_API_KEY, or from the file named in ENTSOE_API_KEY_FILE."""
    key = _str("ENTSOE_API_KEY")
    if key:
        return key
    key_file = _path("ENTSOE_API_KEY_FILE")
    if key_file is not None:
        return key_file.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    raise RuntimeError(
        "No ENTSO-E API key configured. Set ENTSOE_API_KEY (or ENTSOE_API_KEY_FILE) in the .env file "
        "in the repository root (see .env.example)."
    )


if __name__ == "__main__":
    # Print the resolved configuration (no secrets).
    for name in [
        "REPO_ROOT", "MPC_DIR", "TIMEZONE", "COUNTRY_CODE", "DATA_DIR", "MODELS_DIR", "LOAD_MODEL_DIR",
        "MPC_OUTPUT_DIR", "DA_PRICES_CACHE", "DA_PRICES_CACHE_EXTENDED", "SOC_CARRYOVER_FILE",
        "SOC_HISTORY_FILE", "CONFIG_FILE", "RT_ALL_FILE", "INVERTER_LOG_DIR", "PV_MODEL_DIR",
        "WEATHER_FILE", "PRICE_FORECAST_URL", "OPEN_METEO_URL", "LATITUDE", "LONGITUDE", "WEATHER_MODEL",
        "WEATHER_RESOLUTION", "WEATHER_PAST_DAYS", "WEATHER_FORECAST_DAYS",
    ]:
        print(f"{name:26s} = {globals()[name]}")
    has_key = bool(_str("ENTSOE_API_KEY") or _str("ENTSOE_API_KEY_FILE"))
    print(f"{'ENTSOE_API_KEY':26s} = {'set' if has_key else 'NOT SET'}")

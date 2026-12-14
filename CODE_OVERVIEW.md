# Code overview — `Continuous MPC/`

This document explains what each file in `Continuous MPC/` does, how the files depend on each other, and which data they read and write. For setup and running instructions see [README.md](README.md).

## Data flow at a glance

```
                ENTSO-E API                    localhost:8000 price forecaster
                    │                                      │
          ENTSOE_single_run.py (daily 13:30)     ENTSOE_extend.py (every 15 min)
                    │                                      │
                    └──► Data/DA Prices/DA_prices_cache[_extended].parquet
                                                           │
Weather_fetcher ──► weather_df_cached.parquet ──► PV_forecast.py ──┐
                                                                   │
rt_all_2.parquet + inverter_logs/rt_<date>.jsonl ──► Load_forecast_specific_24.py
                                                                   │
                                                                   ▼
                                    MPC_single_run_24.py (every 15 min, via MPC.py)
                                                                   │
                         ┌─────────────────────────────────────────┼──────────────────────────┐
                         ▼                                         ▼                          ▼
          Data/SOC_carryover.parquet               Data/Rolling/SOC_data.parquet   MPC_outputs/<timestamp>/MPC_solution.parquet
          (planned SOC for next run)               (SOC history)                    (full 24 h plan)
```

For the exact schedule of every process and what each MPC run reads, see [docs/TIMING.md](docs/TIMING.md).

All time series use 15-minute resolution and the `Europe/Brussels` timezone. The MPC horizon is 24 h (96 steps).

---

## `settings.py` — configuration

The single place where paths, external URLs and site settings are defined. It loads `.env` from the repository root (python-dotenv), then reads environment variables, falling back to defaults inside `Continuous MPC/`. Relative paths are resolved against the repository root.

- **Paths:** `DATA_DIR`, `MODELS_DIR` / `LOAD_MODEL_DIR`, `MPC_OUTPUT_DIR`, `DA_PRICES_CACHE(_EXTENDED)`, `SOC_CARRYOVER_FILE`, `SOC_HISTORY_FILE`, `CONFIG_FILE`, `RT_ALL_FILE`, `INVERTER_LOG_DIR`, `PV_MODEL_DIR`, `WEATHER_FILE`.
- **Settings:** `TIMEZONE`, `COUNTRY_CODE`, `PRICE_FORECAST_URL`.
- **Secret:** `entsoe_api_key()`.
- **Helper:** `require(value, name)` stops with a clear message when a required setting such as `HOMEMPC_RT_ALL_FILE` is missing.
- **Check:** `python settings.py` prints the resolved configuration, without secrets.

See `.env.example` for every variable.

## `Weather_fetcher/Weather_forecast_save.py` — weather forecast fetcher

A recreation of the author's original weather service, which was not in the repository. It writes the file that `PV_forecast.py` reads.

- **Source:** the Open-Meteo forecast API (free, no key). Open-Meteo provides model forecasts, not measurements.
- **Request:** `minutely_15` (or `hourly`) variables `shortwave_radiation`, `direct_normal_irradiance`, `diffuse_radiation`, `temperature_2m` and `wind_speed_10m` (km/h), with 1 past day and 2 forecast days by default. The weather model defaults to `icon_seamless`, which is what the original author used: DWD ICON, the best short-range model extended by a longer-range one, updated about every 3 h. It can be changed with `HOMEMPC_WEATHER_MODEL`.
- **Location:** `HOMEMPC_LAT` / `HOMEMPC_LON`, otherwise `LAT` / `LON` from the house `config.json`.
- **Processing:** data is requested in UTC and converted to `settings.TIMEZONE`, which avoids daylight-saving ambiguity. It checks that the data is not empty, has no all-missing columns and has the expected row count. It retries with backoff on network and server errors.
- **Output:** `settings.WEATHER_FILE`, a parquet file with a tz-aware index named `time` and the five columns above. It is written atomically (a temporary file, then rename).
- **Running:** `run_once()` fetches once. `--once` on the command line does the same and exits. Without it, the script fetches immediately and then every 15 minutes (at minutes 2, 17, 32 and 47) with APScheduler. A failed fetch keeps the previous file.
- **To check with the original author:** the time resolution (15-min vs hourly) used to train the PV random-forest correction model.

## `ENTSOE.py` — price scheduler

A long-running scheduler that uses APScheduler `BlockingScheduler` in the Europe/Brussels timezone. It launches two scripts as subprocesses:

| Job | When | Script |
|---|---|---|
| `ENTSOE_job` | daily at 13:30 | `ENTSOE_single_run.py` |
| `Extension_job` | every 15 min at :00:45, :15:45, :30:45, :45:45 | `ENTSOE_extend.py` |

It is meant to run permanently, for example in tmux. Each script runs in its own process, so a crash in one run does not kill the scheduler.

## `ENTSOE_single_run.py` — day-ahead price download

- Class `Entsoe` wraps `entsoe-py`'s `EntsoePandasClient`.
- `get_DA_PRICES(start, end)` queries the day-ahead prices for country `BE`. It divides by 1000 to convert €/MWh to €/kWh and converts the result to Europe/Brussels time. It can resample, which is off by default, and it retries every 30 s on API errors.
- `run_retrieve_ENTSOE(FIRST_RUN)` fetches prices from today 00:00 to +2 days and compares them with the cached file. If they differ, it saves the new prices and stops. If they are unchanged, it keeps retrying every 30 s until tomorrow's prices are published. With `FIRST_RUN=True` it stops after one try.
- **Output:** `Data/DA Prices/DA_prices_cache.parquet`, with column `DA_Price` in €/kWh.
- **Needs:** an ENTSO-E API key, from `ENTSOE_API_KEY` (or `ENTSOE_API_KEY_FILE`) via `settings.py`.

## `ENTSOE_extend.py` — extend prices with a forecast

- `Extend_DA_w_forecast(cache_path, country_code, timezone)` calls a **local price-forecast service** at `http://localhost:8000/prices_short` for 30 h in €/kWh. That service is not part of this repo.
- It merges the forecast with the published day-ahead prices, which take priority (`combine_first`).
- **Output:** `Data/DA Prices/DA_prices_cache_extended.parquet`. With this file the MPC always has a full 24 h of prices, including before tomorrow's prices are published around midday.

## `MPC.py` — MPC scheduler

A long-running APScheduler that launches `MPC_single_run_24.py` as a subprocess every 15 minutes, at :00:05, :15:05, :30:05 and :45:05. It allows at most one run at a time.

## `PV_forecast.py` — PV production forecast

A physics-based PV model followed by a machine-learning correction. The output is AC energy in kWh per 15 min.

**`PV_Forecast_Params`** (dataclass) holds the system description:
- `house_id`, `latitude`, `longitude`, `rf_model_folder`
- 19 panels, tilt 34°, azimuth 130° (south-east), STC efficiency 16.6 %, panel area 1.64 × 0.99 m²
- NOCT 45 °C, temperature coefficient −0.42 %/°C
- inverter 4.84 kW at 97.1 % nominal efficiency
- `fitting_factor = 0.8`

**`PV_Forecast`** has three nested parts:

1. **`Weather_model`** reads the cached weather forecast `../Weather_fetcher/Weather_data/weather_df_cached.parquet`. That file is produced by a separate weather service that is not in this repo. Columns used: `shortwave_radiation` (GHI), `direct_normal_irradiance`, `diffuse_radiation`, `temperature_2m` and `wind_speed_10m` (km/h).
2. **`Physics_model`**, using pvlib:
   - `irradiance_poa`: solar position, then plane-of-array irradiance with the Hay-Davies transposition model and albedo 0.15.
   - `module_temperature_and_efficiency`: cell temperature with the NOCT-SAM model, then efficiency = η_STC · (1 + γ (T − 25)).
   - `DC_power_output`: POA · area · efficiency · number of panels, in kW.
   - `inverter_power_output`: the PVWatts inverter model.
   - `fitting_factor_power/energy`: AC power × 0.8, summed to kWh per 15 min. The other `*_energy_yield` steps are intermediate outputs.
3. **`RF_correction_model`**:
   - Loads `rf_model_PV_<house_id>.joblib`, a bundle with `model`, `feature_cols` and `target_col`.
   - Builds features: sin/cos of the solar azimuth, sin of the zenith, POA global/direct/diffuse, and time of day and day of year as sin/cos.
   - Predicts the physics model's **error** and sets it to 0 when POA ≤ 10 W/m².

`run(CORRECTION)` runs the physics and RF parts, then `combine`. The result is `forecasted_energy["forecast_corrected"]`, which equals physics − predicted error, or physics only if `CORRECTION=False`.

**`__main__` block (test only).** It builds a forecast, then uses the external module `rt_all` (not in the repo) to load measured PV from `rt_all_2.parquet` for 25 Mar – 4 Apr 2026. It prints daily errors, WAPE and the average error, and plots measured vs forecast at 15-min resolution. This block doesn't run when the module is imported, as the MPC does.

## `Load_forecast_specific_24.py` — household load forecast

A LightGBM model that forecasts household consumption for the next 24 h (96 × 15 min).

**`Load_Forecaster_Params`** (dataclass) holds:
- the train, validation and test date ranges
- `HORIZON_STEPS = 96`, `period = "15min"`
- `OUTPUT_DIR = Models/Load`
- the LightGBM hyperparameters: DART boosting, 2000 trees, learning rate 0.03, 200 leaves, early stopping after 500 rounds, and so on

**`Load_Forecast_Provider`**:
- **`training__load_data`**
  - Reads `rt_all_2.parquet`, using columns `Timestamp_package`, `HW_active_power_w` (grid meter) and `AC_active_power` (PV inverter).
  - Appends today's live log `inverter_logs/rt_<YYYY-MM-DD>.jsonl`, read safely so that a partly written last line is skipped.
  - Drops rows without a meter value and averages into 15-min bins (`resample_and_keep_dense_bins`). Bins with less than 90 % of the expected 1 Hz samples are set to NaN.
  - Target `Net_load_kWh` = (meter power + PV power) / 1000 × 0.25 h. This is the **gross household consumption**, because the PV that was used on site is added back. It raises an error if any value is negative.
- **`training__make_features`**: features at each origin time.
  - lags 0–4, 1 h, 1 day and 1 week
  - `diff_1`
  - rolling mean, std, min and max over 1 h and 24 h
  - day of week, weekend flag, time of day and day of year (sin/cos), and morning (7–10 h) and evening (17–20 h) peak flags
- **`training__make_future_features`**: the multi-horizon trick. Each origin row is repeated 96 times. Each copy gets the target time's calendar features plus the step features `h_step`, `h_step_sin/cos`, `h_norm` and `h_hours`, so a **single model** predicts every step ahead.
- **`build_origins_by_date`**: selects which origins go into training, validation and test, leaving a 24 h gap at the end of each range.
- **`try_loading_model`**: loads `Models/Load/Load_Forecast_Model.joblib` only if `parameters_saved_model.json` matches the current parameters (except `OUTPUT_DIR`). Otherwise the model is retrained.
- **`training__fit_model` / `training__save_model`**: fits the `LGBMRegressor` with early stopping on the validation set, then saves the model and its parameters.
- **`training__pipeline`**: load → features → origins → load the model or train it. It returns timing information.
- **`predict_from_timestamp(ts)`**: builds the 96 future rows for one origin and returns a `pd.Series` named `forecast_24h` in kWh per 15 min.
- **`testing__*`**: evaluation on the test range (MAE, RMSE) and a plot. Only used from `__main__`.

**`__main__`**: trains or loads the model with hardcoded data paths and runs the test pipeline. It also prints the top 20 feature importances.

## `MPC_single_run_24.py` — one MPC step

This is the core controller, run once per quarter-hour.

**Data classes:**
- `Battery_data`: 11.4 kWh capacity, η = 0.95 (charge and discharge each), 10 kW max charge and discharge, SOC limits 0.2–0.95, degradation cost `c_deg = 1e-3` €/kWh throughput.
- `Contract_data` (Dutch tariff, Zonneplan): supplier fee on import €0.02/kWh, on export −€0.02/kWh, energy tax €0.111/kWh, yearly tax credit €629.

**Helpers:**
- `ts_for_load_forecast`: runs only within 10 min after a quarter-hour boundary. It returns the **previous**, complete bin as the forecast origin.
- `Entsoe_Reader.read_prices()`: reads `DA_Price` from the price cache.
- `SOC_retrieve`: reads the SOC that the previous run planned for this quarter from `Data/SOC_carryover.parquet` and, with `disturb=True`, adds Gaussian noise (σ = 0.02), clipped to [0.2, 0.95]. It falls back to 0.2. **The battery is simulated:** this stands in for a real SOC measurement.

**`MPC.build_MPC(load, pv, prices)`** builds a Pyomo MILP over the 96 time steps *t*, with Δt = 0.25 h:

- **Variables:**
  - `grid_import`, `grid_export` [kWh]
  - `Pcharge`, `Pdischarge` [kW]
  - `SOC` [-]
  - `PV_used` [kWh]
  - binaries `charge_indicator` and `exclusive_grid`
- **Energy balance:** import − export + Pdischarge·Δt − Pcharge·Δt + PV_used = load
- **No simultaneous import and export, and no simultaneous charge and discharge:** big-M constraints with the binaries (grid limit 10 kW, i.e. 2.5 kWh per step).
- **SOC dynamics:** SOC[t₀] = β₀, and SOC[t] = SOC[t−1] + (η·Pcharge − Pdischarge/η)·Δt / Vmax.
- **Terminal constraint:** the SOC after the last step must stay within [β_min, β_max].
- **PV:** 0 ≤ PV_used ≤ PV forecast when curtailment is allowed, otherwise PV_used = PV forecast.
- **Objective** (minimise cost):
  - Without net metering (`salderen=False`, the default):
    Σ (price + supplier fee + energy tax)·import − (price + export fee)·export + c_deg·(Pcharge + Pdischarge)·Δt − 629 · (horizon / year)
  - With net metering (`salderen=True`): energy tax is charged on Σ(import − export) over the horizon instead of per kWh imported.

**`MPC.solve_MPC`**: solves with Gurobi (`SolverFactory("gurobi")`), using all CPU cores but one.

**`MPC_run(...)`** carries out one control step:
1. Load forecast: runs `training__pipeline`, which loads or retrains the model, then `predict_from_timestamp`.
2. PV forecast: reads `config/config.json` (`house_id`, `LAT`, `LON`) and runs `PV_Forecast`.
3. Prices: reads the extended cache if it exists, otherwise the plain cache.
4. Aligns PV and prices to the load forecast index, and raises an error if any timestamp is missing.
5. Gets the initial SOC and appends it to `Data/Rolling/SOC_data.parquet`.
6. Builds and solves the MPC, with PV curtailment allowed and `salderen=False`.
7. **Receding horizon:** stores the planned SOC for the *next* step in `Data/SOC_carryover.parquet`, which the next run reads.
8. If `logging=True`, writes the full plan to `MPC_outputs/<timestamp>/MPC_solution.parquet`. Columns: SOC, charge and discharge (kW), grid import and export (kWh), PV used, load forecast, PV forecast and price.

**`__main__`**: takes the data paths (`FILE_rt_all`, `json_folder`), the price cache path, the house config and the RF model folder from `settings.py`, sets `CORRECTION=True`, then calls `MPC_run` once, passing `rt_all_file` and `json_folder` as arguments. An in-file scheduler is left commented out; `MPC.py` does the scheduling instead.

---

## Known limitations / notes

- **Missing from the repo:** the following are needed to run the code but are not included:
  - `config/config.json`
  - the PV RF model folder
  - `Models/Load`
  - the `Weather_fetcher` service and its cache
  - the `rt_all` module, `rt_all_2.parquet` and `inverter_logs/`
  - the ENTSO-E API key file
  - the `localhost:8000` price-forecast service
- **Configuration:** all paths, URLs and site settings come from `settings.py` (see below).
- **Mixed countries:** prices are Belgian (`BE`), while the tariff and tax structure is Dutch.
- **Simulated battery:** no hardware is controlled. The battery state is simulated, with a noisy carryover of the planned SOC.
- **Author's open to-dos** (notes in `MPC_single_run_24.py`): warm-starting the solver, and a replay mode over past data to study the effect of a shorter horizon.

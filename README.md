# HomeMPC

A home energy management system (HEMS) for a single house with PV panels and a home battery, based on **model predictive control (MPC)**.

Every 15 minutes the system:

1. forecasts the next **24 h** (96 × 15 min) of
   - household electricity consumption (LightGBM model),
   - PV production (pvlib physics model + random-forest error correction),
   - electricity prices (ENTSO-E day-ahead prices, extended with a short-term price forecast);
2. solves a mixed-integer linear program (Pyomo + Gurobi) that decides when to charge or discharge the battery, import or export, and curtail PV, at minimum electricity cost;
3. applies only the first step (receding horizon) and carries the planned battery state of charge (SOC) over to the next run.

> **Note:** the battery is **simulated**; no hardware is controlled. The SOC at the start of each run is the SOC planned by the previous run plus a small random disturbance, which stands in for a measurement.

Original code: [REFORMERS-EnergyValleys/reformers-dt-HomeMPC](https://github.com/REFORMERS-EnergyValleys/reformers-dt-HomeMPC).
A detailed per-file explanation, including the MPC formulation, is in **[CODE_OVERVIEW.md](CODE_OVERVIEW.md)**. `HEMS Overview.pdf` gives a high-level overview of the system.

## Repository structure

```
.
├── Continuous MPC/
│   ├── ENTSOE.py                      # scheduler: price download (daily 13:30) + price extension (every 15 min)
│   ├── ENTSOE_single_run.py           # downloads BE day-ahead prices from ENTSO-E → Data/DA Prices/DA_prices_cache.parquet
│   ├── ENTSOE_extend.py               # extends prices with a local price forecast (localhost:8000) → *_extended.parquet
│   ├── MPC.py                         # scheduler: runs MPC_single_run_24.py every 15 min
│   ├── MPC_single_run_24.py           # one MPC step: forecasts → Pyomo MILP → Gurobi → outputs + SOC carryover
│   ├── PV_forecast.py                 # PV forecast: pvlib physics model + RF correction
│   └── Load_forecast_specific_24.py   # 24 h load forecast with LightGBM (train / load / predict)
├── HEMS Overview.pdf
├── CODE_OVERVIEW.md                   # per-file documentation
├── requirements.txt                   # Python dependencies
├── requirements-lock.txt              # exact versions of a working install (pip freeze)
├── LICENSE                            # MIT
└── README.md
```

Files and folders the scripts create at run time, inside `Continuous MPC/`:
- `Data/DA Prices/DA_prices_cache.parquet` and `DA_prices_cache_extended.parquet`: price caches
- `Data/SOC_carryover.parquet`: the SOC planned for the next run
- `Data/Rolling/SOC_data.parquet`: SOC history
- `MPC_outputs/<timestamp>/MPC_solution.parquet`: the full 24 h plan of each run
- `Models/Load/`: the trained load model and its parameters

## Setup (macOS)

Tested with Python 3.11 (Homebrew).

```bash
# 1. Virtual environment
/opt/homebrew/bin/python3.11 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt   # or requirements-lock.txt for exact versions

# 2. OpenMP runtime, needed by LightGBM on macOS
brew install libomp

# 3. Gurobi licence (free academic licence, e.g. via TU Delft)
#    Get a key at https://www.gurobi.com/academia/ and activate it:
grbgetkey <your-licence-key>   # writes ~/gurobi.lic
```

Without a licence file, `gurobipy` falls back to its bundled size-limited trial licence. That licence is likely too small for the full 96-step MILP.

Quick import check:

```bash
cd "Continuous MPC"
../.venv/bin/python -c "import PV_forecast, Load_forecast_specific_24; from pyomo.opt import SolverFactory; print(SolverFactory('gurobi').available(exception_flag=False))"
```

## Running

All scripts are run from inside `Continuous MPC/` with the venv's Python.

| Script | What it does | Typical use |
|---|---|---|
| `ENTSOE.py` | Long-running scheduler for the two price scripts | Keep running, e.g. in tmux |
| `ENTSOE_single_run.py` | Fetch today's and tomorrow's day-ahead prices once; retries until they change | Manual or via `ENTSOE.py` |
| `ENTSOE_extend.py` | Extend the price cache with the local price forecast | Manual or via `ENTSOE.py` |
| `MPC.py` | Long-running scheduler for `MPC_single_run_24.py` (every 15 min, at hh:00:05, :15:05, …) | Keep running, e.g. in tmux |
| `MPC_single_run_24.py` | One MPC step. Only proceeds within 10 min after a quarter-hour boundary | Manual or via `MPC.py` |
| `Load_forecast_specific_24.py` | Train or load the load model and evaluate it, printing feature importances | Model development |
| `PV_forecast.py` | Run the PV forecast and compare it with measured data | Model development (needs `rt_all`) |

Example:

```bash
cd "Continuous MPC"
../.venv/bin/python ENTSOE.py   # terminal 1
../.venv/bin/python MPC.py      # terminal 2
```

## Required inputs that are not in this repository

The code expects the following. You have to provide them yourself (or get them from the original author) before the scripts can run:

| Input | Used by | Expected location / format |
|---|---|---|
| House config | `MPC_single_run_24.py` | `Continuous MPC/config/config.json` with keys `house_id`, `LAT`, `LON` |
| Measured inverter and meter data | load forecast, PV validation | `rt_all_2.parquet` with columns `Timestamp_package`, `HW_active_power_w` (grid meter, W), `AC_active_power` (PV AC, W) |
| Today's live log | load forecast | `inverter_logs/rt_<YYYY-MM-DD>.jsonl` (one JSON record per line, same columns) |
| `rt_all.py` module | `PV_forecast.py` `__main__` only | Provides `rt_all_provider` (`load_data`, `calculate_daily_energy`, `df_period_energy_15min`) |
| PV RF correction model | `PV_forecast.py` | `../PV forecasting/Together/Model Save/rf_model_PV_<house_id>.joblib` (dict with `model`, `feature_cols`, `target_col`) |
| Weather forecast cache | `PV_forecast.py` | `../Weather fetcher/Weather_data/weather_df_cached.parquet`, produced by a separate weather service |
| ENTSO-E API key | `ENTSOE_single_run.py` | A text file with the key (path is hardcoded, see below) |
| Short-term price forecast service | `ENTSOE_extend.py` | HTTP service at `http://localhost:8000/prices_short` |

The trained load model (`Models/Load/`) is created automatically on the first run if it does not exist, provided the measured data is available.

## Known limitations

- **Hardcoded paths:** the data, log and API-key paths point to the original author's machines (`/Users/brechtgoethals/...`, `/home/brecht1949/...`). Adapt them in `ENTSOE_single_run.py`, `MPC_single_run_24.py`, `Load_forecast_specific_24.py` and `PV_forecast.py`.
- **Globals in `MPC_run`:** `MPC_run` (in `MPC_single_run_24.py`) uses the globals `FILE_rt_all` and `json_folder`, which are only defined in that file's `__main__` block. Run it as a script; importing `MPC_run` from elsewhere fails.
- **Countries mixed:** prices are Belgian (`BE`), while the contract, tax and net-metering (*salderen*) terms are Dutch.
- **Simulated battery:** the SOC is not measured. It comes from the previous plan plus Gaussian noise (σ = 0.02).
- **Platforms:** Windows is not supported by `MPC_single_run_24.py`.

## License

MIT, see [LICENSE](LICENSE). © 2026 REFORMERS Energy Valleys.

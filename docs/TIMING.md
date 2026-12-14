# Timing walk-through of the original HomeMPC code

This document describes **when each process runs, which data it uses, and how the processes depend on each other** in the original code (branch `main`). It follows one example day, **Wednesday 10 December 2026**, in Europe/Brussels time.

Everything below comes from the code. Processes that are not in this repository are marked *(not in repo)*; their timing is unknown or inferred.

---

## 0. Conventions

- **Time grid:** all series use 15-minute bins. A bin is **labelled by its start time**, because pandas `resample("15min")` labels left: `10:15` means the interval 10:15:00–10:29:59.
- **Horizon:** each MPC run plans **96 bins = 24 h**.
- **The three inputs each have their own clock:**
  - load measurements arrive continuously;
  - the weather forecast (and from it the PV forecast) is refreshed every few hours;
  - real day-ahead (DA) prices arrive once a day, and the price forecast is refreshed every 15 min.

---

## 1. Processes running all day

| # | Process | Trigger / schedule | Reads → writes |
|---|---|---|---|
| 1a | **Measurement logger** *(not in repo)* | continuous, about **1 sample per second** | inverter + meter (`HW_active_power_w`, `AC_active_power`) → `inverter_logs/rt_<YYYY-MM-DD>.jsonl`, one file per day; a new file starts at 00:00 |
| 1b | **History consolidation** *(not in repo)* | unknown | daily logs → `rt_all_2.parquet` (full history) |
| 1c | **Weather service** (`Weather_forecast_save.py`; original not in repo, recreated in `Weather_fetcher/`) | original: unknown. Recreation: :02, :17, :32, :47. The ICON model behind it updates about **every 3 h**. | Open-Meteo → `weather_df_cached.parquet` |
| 1d | **EpexPredictor** (Docker, port 8000) | refreshes prices **hourly**, and **every 5 min from 13:00** until tomorrow's prices appear; weather every 3 h; gas every 12 h; retrains when data changes | answers HTTP requests |
| 1e | **Price extension** (`ENTSOE_extend.py`, via `ENTSOE.py`) | **:00:45, :15:45, :30:45, :45:45** | `DA_prices_cache.parquet` + `GET /prices_short` (30 h ahead) → `DA_prices_cache_extended.parquet`; real prices take priority (`combine_first`) |
| 1f | **DA price download** (`ENTSOE_single_run.py`, via `ENTSOE.py`) | daily at **13:30:00**, then retries every 30 s while the result equals the cache | ENTSO-E, window *today 00:00 → +2 days* → `DA_prices_cache.parquet` |
| 1g | **MPC** (`MPC_single_run_24.py`, via `MPC.py`) | **:00:05, :15:05, :30:05, :45:05** | see section 4 |

The logger drops bins with **fewer than 810 of the expected 900 samples** (90 % of 1 Hz × 900 s) in `resample_and_keep_dense_bins`.

### Day at a glance

```
00:00 ──────────────── 12:45–13:00 ── 13:30:00 ─ 13:30:45 ─ 13:45:05 ─────────── 24:00
  │ real prices: today only           │          │          │
  │ extension fills tomorrow          │          │          first MPC with 96 real prices
  │ from EpexPredictor                │          extension merges real prices
  │                  DA results       DA download (ENTSOE_single_run.py)
  │                  published        → real prices until tomorrow 23:45
  │
  │ every 15 min:  MPC at :x5:05 → price extension at :x5:45 → (next) MPC at :x5:05 + 15 min
  │ continuously:  logger at ~1 Hz → today's jsonl
  │ about every 3 h: new ICON weather run → weather file (fetched at :02/:17/:32/:47 on this branch)
```

### One 15-minute cycle

```
10:00:00 ─────────── 10:15:00 ─ 10:15:05 ──────────────── 10:15:45 ──────── 10:30:00 ─ 10:30:05
   │ bin 10:00 being        │      │ MPC: origin = 10:00            │ extension writes │ next MPC reads
   │ measured (1 Hz)        │      │ load → PV → prices (file of    │ a new price file │ SOC planned for
   │                        │      │ 10:00:45) → SOC (planned for   │ (used at 10:30)  │ 10:30 + noise
   │                        │      │ 10:15 + noise) → MILP          │                  │
   │                        │      │ → plan 10:15 … tomorrow 10:00  │                  │
   │                        │      │ → carry-over SOC[10:30]        │                  │
```

---

## 2. 00:00–00:15: the day starts

**State at midnight**
- The real-price cache was written yesterday (9 Dec) at 13:30, with window "today 00:00 → +2 days". It covers **9 Dec 00:00 → 10 Dec 23:45**. There are no real prices for 11 Dec yet.
- A new log file `rt_2026-12-10.jsonl` has just started and is almost empty.

**00:00:05: MPC run**
- **Origin:** `ts_now` = 00:00:05 is within 10 min of bin 00:00, so the origin is the previous bin, **9 Dec 23:45**.
- **Horizon:** 10 Dec **00:00 → 23:45**.
- **Prices:** the whole horizon is covered by real DA prices, with 0 forecast bins.
- **Load data (weak spot):** `training__load_data` reads only `rt_all_2.parquet` and **today's** log file. The origin bin 23:45, and the rest of yesterday, are in **yesterday's** file, which is not read. If the parquet has not been updated by midnight:
  - `lag_0` and the other recent lags are **NaN**;
  - the 1-day lag is affected as well;
  - the code only prints *"Warning: … NaN values in features"* and predicts anyway. LightGBM accepts NaN, but the forecast quality drops.

**00:00:45: extension**
- Requests 00:00 → 11 Dec 06:45.
- Real prices win until 23:45; the forecast fills 11 Dec 00:00–06:45.

---

## 3. 00:15 → 13:30: the forecast share of the price horizon grows

The horizon moves forward by one bin per run, but real prices end at 10 Dec 23:45. So every run uses one more forecast bin:

| MPC run | Horizon | Real-price bins | Forecast-price bins |
|---|---|---|---|
| 00:00:05 | 10 Dec 00:00 → 23:45 | 96 | 0 |
| 00:15:05 | 00:15 → 11 Dec 00:00 | 95 | 1 |
| 06:00:05 | 06:00 → 11 Dec 05:45 | 72 | 24 (25 %) |
| 12:00:05 | 12:00 → 11 Dec 11:45 | 48 | 48 (50 %) |
| 13:30:05 | 13:30 → 11 Dec 13:15 | 42 | **54 (56 %)**, the maximum |
| 13:45:05 | 13:45 → 11 Dec 13:30 | 96 | 0 |

**One-quarter delay:** the MPC at :x5:05 reads the extended file written at the *previous* :x0:45 (or :x5:45), about 15 min 20 s earlier. This is because the extension runs 40 s *after* the MPC.

---

## 4. Anatomy of one MPC run (example: 10:15:05)

1. **Gate (`ts_for_load_forecast`):** 10:15:05 − 10:15:00 = 5 s < 10 min, so the run proceeds. A run that starts more than 10 min late does **nothing**, apart from a printed message.
2. **Origin:** the last *completed* bin, **10:00** (10:00–10:15). Bin 10:15 has only about 5 s of data, so it is dropped as sparse.
3. **Load data:**
   - read **all** of `rt_all_2.parquet` (1 Hz rows) plus today's log rows newer than the parquet's last timestamp;
   - average into 15-min bins and drop sparse bins;
   - compute consumption = meter + PV, in kWh per bin.

   This is the heaviest step.
4. **Features at the origin (10:00):**
   - `lag_0` = 10:00 bin;
   - `lag_1…4` = 09:45, 09:30, 09:15, 09:00 (`lag_4` is the 1-hour lag);
   - `lag_96` = yesterday 10:00;
   - `lag_672` = 3 Dec 10:00;
   - `diff_1`;
   - rolling mean/std/min/max over 4 and 96 bins;
   - calendar features.
5. **Model (`try_loading_model`):** if the saved parameters match the current ones, it loads `Load_Forecast_Model.joblib`. Otherwise it **retrains inside this run** (2000 DART trees, several minutes).
6. **Load forecast:** 96 values, **10:15 → 11 Dec 10:00** (steps h = 1…96 after the origin).
7. **PV forecast:**
   - reads whatever weather file exists, possibly up to about 3 h old (the ICON cycle). **Its age is not checked.**
   - runs the physics model, then the RF correction, giving kWh per bin;
   - cuts the result to the 96 load timestamps.
8. **Prices:** reads the extended cache (written at 10:00:45) and cuts it to the same 96 timestamps. A missing timestamp raises an error, and the run fails.
9. **Initial SOC (`SOC_retrieve`):**
   - `SOC_carryover.parquet` holds the SOC that the **10:00 run planned for 10:15**;
   - the lookup key is `ts_now.floor("15min")` = 10:15;
   - Gaussian noise σ = 0.02 is added and the result clipped to [0.20, 0.95], to imitate a measurement;
   - the value is appended to `Rolling/SOC_data.parquet`.
10. **Optimisation:** builds the MILP over 10:15 → 11 Dec 10:00 with SOC[10:15] fixed to that value, and solves it with Gurobi (seconds).
11. **Carry-over:** writes SOC[**10:30**], the planned SOC at the end of the first bin, to `SOC_carryover.parquet`, overwriting it. The 10:30 run looks up exactly 10:30.
12. **Logging:** writes the full 96-bin plan to `MPC_outputs/2026-12-10_10-15-05/MPC_solution.parquet`.

**Consequences**
- The plan for bin 10:15 is ready only at 10:15:05 plus the run time: tens of seconds, or minutes when retraining. In a real system the first bin's command would be applied late.
- **If one run is skipped or fails** (e.g. 10:30), the 10:45 run looks for 10:45 in the carry-over file, finds only 10:30, and **resets the SOC to 0.20 (empty)**.

---

## 5. 12:45–13:45: tomorrow's prices arrive

| Time | Event |
|---|---|
| ~12:45–13:00 | DA auction results for 11 Dec are published (ENTSO-E / EPEX). |
| from 13:00 | EpexPredictor checks every 5 min and picks them up. Its answers for 11 Dec are then mostly the real prices. |
| 13:30:00 | `ENTSOE_single_run.py` fetches 10 Dec 00:00 → 11 Dec 23:45. The result differs from the cache (9–10 Dec), so it is saved and the script stops. Real prices now cover until **11 Dec 23:45**. |
| 13:30:05 | MPC still reads the extended file from 13:15:45, so it uses 54 forecast bins (the maximum). |
| 13:30:45 | The extension merges the new real prices, and the forecast part disappears. |
| 13:45:05 | First run in which all 96 prices are real. |

**Edge cases in the download loop**
1. **ENTSO-E is late (after 13:30):** the new data (10 Dec only) still differs from the old cache (9–10 Dec), so the script **saves it and stops**. Tomorrow's real prices are not fetched that day, and the MPC relies on EpexPredictor for 11 Dec until the next day's download.
2. **Run when the cache is already up to date** (e.g. a manual rerun): the result equals the cache, so it retries every 30 s **with the same dates forever**. The scheduler (`max_instances=1`) then skips the next days' 13:30 jobs.

---

## 6. 13:45 → 24:00: all prices are real

- Horizons such as 18:00 → 11 Dec 17:45 lie within the real prices (until 11 Dec 23:45), so the extension changes nothing.
- The last run of the day is 23:45:05 (horizon 23:45 → 11 Dec 23:30).
- At 00:00 the cycle starts again (section 2), and the extension matters again from 00:15.

---

## 7. Summary: what goes into a run at time *t*

| Input | Content | Age / reliability |
|---|---|---|
| Load history | measured up to the end of the previous bin | fresh during the day; **at risk at midnight** if the parquet is not updated |
| Load forecast | predicted from that origin for 96 bins | uses the saved model; retrained only when parameters change |
| PV forecast | from the latest weather file | up to about 3 h old; **staleness not checked** |
| Prices | real until the end of today (before 13:30) or tomorrow (after); the rest forecast | forecast share 0–56 % of the horizon; refreshed every 15 min but read with about a 15-min delay |
| Initial SOC | previous run's plan + noise | **resets to 0.20** if the previous run is missing |

---

## 8. Known timing issues

| Issue | Where | Effect |
|---|---|---|
| **Midnight data gap** | `training__load_data` reads only *today's* jsonl + `rt_all_2.parquet` | right after midnight the recent and 1-day lags are NaN unless the parquet is already updated; only a warning is printed |
| **SOC reset after a missed run** | `SOC_retrieve` looks up exactly `ts_now.floor("15min")` | if one run is skipped or fails, the next run finds no entry and starts the battery at 0.20 (empty) |
| **Late DA publication** | `run_retrieve_ENTSOE` saves as soon as the data differs from the cache | if prices are not out at 13:30, today-only data is saved and tomorrow's real prices are not fetched that day |
| **Endless retry** | same loop, fixed start/end dates | if the cache is already up to date, it retries every 30 s forever and blocks later 13:30 jobs (`max_instances=1`) |
| **Retraining inside the 15-min loop** | `training__pipeline` / `try_loading_model` | full history reloaded every run; a parameter mismatch triggers training of several minutes inside the cycle |
| **15-min price delay** | extension at :x5:45, MPC at :x5:05 | each run uses the price file from the previous quarter; real prices are first used at 13:45 |
| **No weather freshness check** | `PV_forecast.Weather_model` | an old weather file is used silently until it no longer covers the horizon |
| **Silent skip** | `ts_for_load_forecast` 10-min guard | a run starting more than 10 min after the quarter does nothing |
| **Possible PV/load label shift** *(to verify)* | Open-Meteo labelling vs pandas left labels | PV may be shifted 15 min relative to load (see section 9) |

---

## 9. Open points to check

- **Open-Meteo interval labelling:** Open-Meteo's 15-min radiation values probably describe the **preceding** 15 minutes, so "10:15" would mean 10:00–10:15. The load bins use **start labels** (10:15 = 10:15–10:30). If so, the PV forecast is shifted by 15 min relative to load. Verify this in the Open-Meteo documentation, and ask the original author whether it was corrected for.
- **Unknown schedules:** ask the original author about the weather service, the measurement logger, and the update of `rt_all_2.parquet`.
- **Comment vs code:** a comment in `MPC_single_run_24.py` says the price download runs at 12:55, but `ENTSOE.py` schedules it at **13:30**.

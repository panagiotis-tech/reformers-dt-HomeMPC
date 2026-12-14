# HomeMPC → REFORMERS Digital Twin: question list

A working list of open questions about moving HomeMPC into the REFORMERS Digital Twin (DT) framework.

Background reading:
- Widl, Dünser & Groen, *A Framework for Digital Twin Runtime and Lifecycle Management* (2026).
- [TIMING.md](TIMING.md): timing of the current code.

## How to use this list

Tag every question with **one layer** and, if someone else has to answer it, with **who to ask**.

| Tag | Layer | Question it covers | Paper |
|---|---|---|---|
| **[L1]** | Model logic | *What* does HomeMPC compute (forecasts, MPC)? | §I |
| **[L2]** | Runtime environment (RDP) | *Where/how* does it run, and how does data flow (Redis stream, crawler, Timescale, Grafana)? | §V, Fig. 3 |
| **[L3]** | Model generation & deployment | *How* does it get onto the server (generator, registry, CI)? | §VI, Fig. 4–6 |

**Who to ask:**
- **@Brecht** (original author)
- **@Sup** (supervisor)
- **@AIT** (RDP / Model API authors: Widl, Dünser)
- **@Jort** (J. A. Groen, TU Delft, paper co-author)
- **@WTG** (withthegrid, Teleport)
- **@CIRCE** (PV forecast service)
- **@Self** (find out yourself: docs, tutorial, experiments)

**Status:**
- ☐ open
- ◐ partly answered
- ☑ answered (write the answer and its source underneath)

> Rule of thumb: park [L3] questions until HomeMPC runs locally as a plain container next to Redis (after the AIT-RDP `rdp-tutorial`).

---

## 0. Mapping HomeMPC onto the paper (reference)

**Fig. 3 (runtime environment) applied to HomeMPC:**

| Fig. 3 block | HomeMPC today | HomeMPC in the RDP |
|---|---|---|
| data import (real-time in / API in) | logger → `rt_<date>.jsonl`; `ENTSOE_single_run.py`; `ENTSOE_extend.py`; `Weather_forecast_save.py` | data crawler sources: Teleport (MQTT/InfluxDB/custom), `entsoe_da` (built-in), `open_meteo` (built-in, `minutely_15`, `icon_seamless`), EpexPredictor (custom source) |
| data stream | Parquet files | Redis streams |
| DT model | `MPC.py` + `MPC_single_run_24.py` + forecasts (APScheduler, every 15 min) | `homempc` container: reads inputs from the stream, writes forecasts + plan back |
| stream export (real-time out) | none (simulated battery) | actuation: plan → Teleport `PUT /v2/schedule/` |
| database sync + database | `rt_all_2.parquet`, `MPC_outputs/`, SOC files | rdp-redsql → TimescaleDB (`measurements`, data points via `get_or_create_data_point_id`) |
| database export / API out | none | Grafana dashboards (forecast vs actual, SOC, plan, cost) |

**Lifecycle stages (Fig. 1) as a roadmap:**

| Stage | For HomeMPC | Status |
|---|---|---|
| 1 Plan | objective, assets, decisions, data needs, success metrics | ◐ |
| 2 Design | modelling approach, IO data model, minimal prototype | ← current |
| 3 Validate | replay on historical data, live test, calibration, security | ☐ |
| 4 Operate | deployment at the pilot, monitoring | ☐ |
| 5 Evolve | retraining, more houses, versions, rollbacks | ☐ |

**Templates in the public repos:**
- *Runtime:* `AIT-RDP/rdp-tutorial` (steps 1–7), `REFORMERS-EnergyValleys/example-rdp-setup`.
- *Model repo:* `reformers-dt-wind-gen-fc-model` (`model-src/`, `GENERATOR-MANIFEST.yml`, CI).
- *Service repo:* `reformers-dt-wind-gen-fc-service` (compose file, `model-request.yaml`, crawler and data-sync configs, Grafana, CI).
- *Generator example:* `example-model-generator`.

---

## 1. Scope & planning (lifecycle stage 1)

- ☐ [L1][@Sup] What exactly is the thesis objective? Deploying and evaluating HomeMPC at a real pilot, or method development (forecasting, terminal SOC, horizon) on replayed data, or both?
- ☐ [L1][@Sup] Which success metrics should be used? E.g. cost vs a no-battery / rule-based baseline, cost vs perfect foresight, forecast MAE per lead time, self-consumption, constraint violations, uptime.
- ☐ [@Sup][@WTG] Which pilot houses (location, number)? Is there a physical battery? Is it AC-coupled or hybrid? Which inverter and P1 meter?
- ☐ [@Sup] What is the timeline for access to real houses and Teleports?
- ☐ [L1][@Sup] Which contract and tariff should be assumed (NL dynamic contract, Zonneplan-like fees, energy tax, end of net metering on 1 Jan 2027)?

## 2. Model logic [L1] (design)

- ☐ [L1][@Brecht] `c_deg`: the code uses 0.001 €/kWh, the thesis uses 0.02 €/kWh. Which one was intended?
- ☐ [L1][@Brecht] Export fee sign: the code has `verkoopvergoeding = -0.02` (export earns p − 0.02); the thesis says +0.02 remuneration. Which is correct?
- ☐ [L1][@Brecht] Should the load model use the tuned thesis settings (gbdt, 1000 trees, 31 leaves, weekly retraining, 11-month window) instead of the repo's DART settings?
- ☐ [L1][@Brecht] How was the PV fitting factor 0.8 determined?
- ☐ [L1][@Self] Open-Meteo 15-min radiation: is it the average of the *preceding* 15 min? Does the PV forecast need a 15-min shift? (See TIMING.md.)
- ☐ [L1][@Self] Terminal SOC: test no terminal value vs a terminal value vs a cyclic constraint, and 24 h vs other horizons, in replay.
- ☐ [L1][@Self] Load target with a real battery: is household consumption = meter + PV − charge + discharge? What does `AC_active_power` contain with a hybrid inverter?
- ☐ [L1][@Self] What should replace the simulated SOC carry-over: the measured SOC from the Teleport, with a fallback when the measurement is missing?
- ☐ [L1][@Self] Intraday PV correction from recent measurements: is it worth it?

## 3. Data sources & IO data model [L2]

- ☐ [L2][@WTG] How do the REFORMERS Teleports expose measurements: data forwarding via MQTT / InfluxDB, or the REST API? Which signals, units, sign conventions and sample rate?
- ☐ [L2][@WTG] Teleport actuation: is `PUT /v2/schedule/` (setBatteryOperation, setSolarOperation, setNodeConstraints) the right interface? Rate limits? Is there a test or sandbox device?
- ☐ [L2][@AIT] Does a Teleport / withthegrid data crawler source already exist anywhere in REFORMERS? If not, are the built-in `mqtt` / `influxdb` sources enough?
- ☐ [L2][@AIT] What are the naming conventions for Redis streams and Timescale data points (`observation_type`, `id`, `location_id`, `data_provider`)?
- ☐ [L2][@Self] Define HomeMPC's IO data model: input streams (measurements, weather, prices, SOC) and output streams (load/PV forecasts, plan, setpoints, solver status), with units and timestamp conventions (bin start, UTC).
- ☐ [L2][@Self] Can `rdp-regularizer` replace `resample_and_keep_dense_bins` (1 Hz → 15-min grid, gap handling)?
- ☐ [L2][@Self] EpexPredictor: run it as its own container plus a custom crawler source, or keep the call inside the HomeMPC model?
- ☐ [L2][@CIRCE][@Sup] Are the pilot houses in the Bucklemeere PV inventory? Should HomeMPC reuse CIRCE's `pv_forecast_model_and_services` instead of its own PV physics model?
- ☐ [L2][@AIT][@Jort] Should house, PV and battery parameters live in the knowledge graph (GraphDB), as in the wind model?

## 4. Runtime & hosting [L2]

- ☐ [L2][@Sup][@AIT] Where will the service run? Options: the AIT `reformers-dev` server, a production DT server, a local partner's server, or a local box per site.
- ☐ [L2][@Sup] Who operates and monitors it? Who is on call if battery control fails?
- ☐ [L2][@Sup] GDPR and data agreements for household measurements on that server. What is the retention period?
- ☐ [L2][@Sup][@AIT] Is the academic Gurobi WLS licence allowed on a project server? If not, is an alternative solver needed (e.g. HiGHS)?
- ☐ [L2][@Self] Safety and fallbacks: what happens if the model or server is down (Teleport fallback, the 24 h schedule)? Which monitoring and alerts are needed?
- ☐ [L2][@Self] Forecast archive: store every forecast with its issue time in Timescale.

## 5. Model generation & deployment [L3] (park until the model runs locally)

- ☐ [L3][@AIT] Access to the Model API & container registries (`reformers-dev.ait.ac.at`, ports 8082/8083), and credentials.
- ☐ [L3][@AIT] Which GitLab instance and runners deploy REFORMERS services? Does HomeMPC need to be mirrored from GitHub to GitLab?
- ☐ [L3][@AIT] Which versions of the `ait1/*` images (`latest-dev`?) and of `pyrdp-commons` should be pinned?
- ☐ [L3][@Self] Which `generation_parameters` vs runtime `parameters` should HomeMPC's `GENERATOR-MANIFEST.yml` have (e.g. HOUSE_ID, horizon, stream names, Gurobi WLS env vars)?
- ☐ [L3][@Self] One model instance per house, or one model handling several houses?

## 6. Files still needed from Brecht

- ☐ [@Brecht] `config/config.json` (house_id, LAT, LON)
- ☐ [@Brecht] `Models/Load/Load_Forecast_Model.joblib` + `parameters_saved_model.json`
- ☐ [@Brecht] `rf_model_PV_<house_id>.joblib` + the RF training script
- ☐ [@Brecht] `rt_all_2.parquet`, `inverter_logs/`, `rt_all.py`
- ☐ [@Brecht] Logger (RPi, Modbus, HomeWizard), the midnight consolidation script, his original weather service
- ☐ [@Brecht] `teleport_data_processing` and any Teleport code

---

## Answered

*(Move questions here with their answer and source.)*

- ☑ **Logger hardware / data source.** RPi 4B; inverter via serial Modbus; HomeWizard P1 via Wi-Fi; ~1 Hz; no physical battery. *Source: Brecht thesis §3.8.*
- ☑ **When `rt_all_2.parquet` is updated.** Daily JSONL → Parquet "shortly after midnight". *Source: thesis §3.8.*
- ☑ **PV RF training data.** Stored historical PV *forecasts* vs measured production. *Source: thesis §3.8.*
- ☑ **Why no terminal SOC value.** Deliberate: only terminal feasibility, argued for a 48 h horizon. *Source: thesis §3.3.3.5.*
- ☑ **The €629 term.** Yearly energy-tax reduction; a constant with no effect on decisions. *Source: thesis §4.3.1 + code.*
- ☑ **Why the code defaults to BE.** His simulation households were Belgian (Fluvius). Use NL for REFORMERS. *Source: thesis §3.5.1.*
- ☑ **Is the public `Thesis_public` repo the HEMS code?** No, it is the simulation study only. *Source: GitHub.*
- ☑ **Who hosts the Model API & registry.** AIT (`reformers-dev.ait.ac.at`). Where the service runs is not fixed: any machine with Docker + a GitLab runner. *Source: wind-gen-fc-service CI + paper §V.*

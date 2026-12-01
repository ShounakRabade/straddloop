# Options Strategy Lab

A research tool for NSE option strategies. It turns informal rules into formal,
configurable simulators and then measures the rules after costs. Four strategies share the cost
model, fill rounding, Black-Scholes, metrics conventions and chart set:

1. **Intraday ATM short straddle** (`docs/RULES.md`, `straddle_lab/simulator.py`)
2. **30-minute opening range breakout with long calls/puts** (`docs/ORB_RULES.md`, `straddle_lab/orb.py`).
   It is a separate module: none of its parameters touch the straddle, and the straddle's tests
   are unchanged.
3. **Monthly four-leg stock-options structure** on RELIANCE, HDFCBANK, ICICIBANK and SBIN: short
   OTM call and put about 5% out, protective options exactly ₹50 of strike beyond each actual short
   strike, independent lots (baseline 3 short / 5 long), a net target of 10% of initial margin and two
   exit policies (`docs/FOURLEG_RULES.md`, `straddle_lab/fourleg.py`). Daily data. Separate module;
   the straddle and ORB modules and their tests are unchanged.

4. **Previous-day gainers/losers momentum** on F&O stocks: rank the top N (default 50) by previous-day
   turnover, take the top K (default 5) gainers and K losers by previous-day % change, and trade them
   from 09:30 to 14:30 (both editable): momentum on Mon/Wed/Fri (buy ATM calls on gainers, ATM puts or
   short stock on losers), reversal on Tue/Thu, per-weekday mode editable. Options or the stock itself
   (leverage and margin interest optional). Every input passes a data-quality report, and a FAIL verdict
   refuses the backtest (`docs/MOMENTUM_RULES.md`, `straddle_lab/momentum.py`). Separate module; the
   other strategies and their tests are unchanged.

**Real data: Dhan.** `straddle_lab/dhan/` downloads DhanHQ's expired-options candles into a local cache,
checks them, converts them to the lab's format and backtests any date range. See `docs/DHAN_DATA.md`.
`python -m straddle_lab.dhan momentum-data` pulls the stock data for Strategy 4 and writes the dataset the website Lab imports (`docs/DHAN_DATA.md` section 8).

**No historical market data ships with the lab.** The sandbox it was built in could not reach
NSE or any data vendor, so every number you see before importing your own data comes from a
labelled synthetic model, with dates in 2099.

## Layout

| Path | What it is |
|---|---|
| `docs/RULES.md` | Straddle: formal rule definition, every ambiguity and the chosen default |
| `docs/ORB_RULES.md` | ORB: formal rule definition, every ambiguity and the chosen default |
| `docs/FOURLEG_RULES.md` | Four-leg: formal rules, defaults for what the spec left open, margin model |
| `docs/FOURLEG_RESEARCH_REPORT.md` | Four-leg: structural points, synthetic illustration (labelled), next experiments |
| `docs/ORB_RESEARCH_REPORT.md` | ORB: structural weaknesses, synthetic experiment results (labelled), next experiments |
| `docs/MOMENTUM_RULES.md` | Momentum: formal rules, defaults for what the idea left open, data-quality checks and what they cannot see |
| `docs/DHAN_DATA.md` | Dhan expired-options loader: token, sample pull, full pull, quality checks, backtests |
| `straddle_lab/dhan/` | Dhan client, SQLite cache, resumable downloader, quality checks, converter, CLI (`python -m straddle_lab.dhan`) |
| `docs/DATA_AND_ASSUMPTIONS.md` | Data requirements, sources, execution and cost assumptions |
| `docs/TEST_REPORT.md` | What is verified, what is not |
| `docs/RESEARCH_REPORT.md` | Straddle: structural weaknesses, what the synthetic runs show (and do not), next experiments |
| `straddle_lab/` | Python engine: `config`, `costs`, `simulator`, `data` (CSV import + validation), `synthetic`, `metrics`, `backtest` (variants, sensitivity, walk-forward, both strategies), `orb` (Strategy 2), `cli` |
| `web/engine.js` | Browser port of the engine, kept identical to Python by `tools/parity_check.py` |
| `web/fourleg_engine.js` | Browser port of the four-leg module, kept identical by `tools/parity_fourleg.py` |
| `straddle_lab/momentum.py`, `momentum_data.py` | Strategy 4 engine; CSV import, data-quality validator, synthetic data, dashboard export |
| `web/momentum_engine.js` | Browser port of the momentum engine, kept identical by `tools/parity_momentum.py` |
| `web/index.html`, `web/app.js`, `web/orb_ui.js`, `web/fourleg_ui.js`, `web/momentum_ui.js` | The interactive dashboard (published as an Artifact); a header switch picks the strategy |
| `tests/` | 176 pytest tests (44 straddle + data/metrics, 26 ORB, 22 four-leg, 30 Dhan loader against an offline fake API, 54 momentum) |
| `tools/` | `parity_check.py`, `parity_fourleg.py` and `parity_momentum.py` (Python vs JS), `find_scenario_seeds.py` |

## Running

```bash
pip install -r requirements.txt
python -m pytest -q                       # rule tests
python tools/parity_check.py              # Python vs browser engine (needs node)

# your data (format in docs/DATA_AND_ASSUMPTIONS.md)
python -m straddle_lab.cli validate    --underlying u.csv --options o.csv
python -m straddle_lab.cli backtest    --underlying u.csv --options o.csv --out results/
python -m straddle_lab.cli compare     --underlying u.csv --options o.csv
python -m straddle_lab.cli sensitivity --underlying u.csv --options o.csv
python -m straddle_lab.cli walkforward --underlying u.csv --options o.csv
python -m straddle_lab.cli backtest ... --config my_overrides.json --from 2024-01-01 --to 2024-12-31 --day-type non_expiry

# Strategy 2: add --strategy orb to any command
python -m straddle_lab.cli backtest    --strategy orb --underlying u.csv --options o.csv --out results/
python -m straddle_lab.cli compare     --strategy orb --underlying u.csv --options o.csv

# Strategy 3: daily option rows (bhavcopy-like); underlying and margin files optional
python -m straddle_lab.cli validate --strategy fourleg --options o.csv --underlying u.csv
python -m straddle_lab.cli backtest --strategy fourleg --options o.csv --underlying u.csv [--margin-csv m.csv] --out results/
python -m straddle_lab.cli compare  --strategy fourleg --options o.csv --underlying u.csv     # sweeps
python tools/parity_fourleg.py

# Strategy 4: three CSVs (daily closes + turnover, stock bars, option bars); see docs/MOMENTUM_RULES.md
python -m straddle_lab.cli validate --strategy momentum --daily d.csv --stock-bars s.csv --option-bars o.csv [--bhavcopy b.csv]
python -m straddle_lab.cli backtest --strategy momentum --daily d.csv --stock-bars s.csv --option-bars o.csv --config my.json --out results/
#   --allow-flagged runs despite FAIL checks (labelled DATA FLAGGED); --export-dataset x.json --from .. --to .. feeds the dashboard
python -m straddle_lab.cli synthetic --strategy momentum --days 40       # illustrative only
python tools/parity_momentum.py

# Dhan expired options (token in .env as DHAN_ACCESS_TOKEN; see docs/DHAN_DATA.md)
python -m straddle_lab.dhan sample   --from 2025-10-06 --to 2025-10-17
python -m straddle_lab.dhan fetch-bhavcopy --from 2021-12-01 --to 2026-10-31 --every week   # real expiries, lot sizes
python -m straddle_lab.dhan download --from 2021-12-01 --to 2026-10-31 --strikes ATM+-10
python -m straddle_lab.dhan backtest --strategy straddle --from 2022-01-01 --to 2026-10-31 --lots 2 --strike-offset 0

# illustrative only
python -m straddle_lab.cli synthetic --strategy fourleg --months 24
python -m straddle_lab.cli synthetic --days 120
python -m straddle_lab.cli synthetic --days 120 --strategy orb
```

`backtest` writes `trades.csv`, `daily.csv`, `run.json` (full config, config hash, metrics) and
`data_report.json`.

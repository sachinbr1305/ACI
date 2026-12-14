# L&D Competency Pipeline — Assignment I

BITS Pilani WILP. Takes employee profiles, JDs, a training catalogue and
schedule feeds, runs them through quality gates, computes features, and
produces a learning plan per employee. When a schedule disruption lands
(release crunch, audit week, hotfix), the affected plans are re-packed and
the before/after diff is saved.

Three journeys are covered: new-hire onboarding, internal promotion, and a
work-stack / PoC shift. Two extra cases exist just to prove the fairness
handling (night shift, approved leave), plus one deliberately broken record
that should end up in quarantine.

## Layout

```
01_ingestion/       load raw inputs -> Bronze JSONL, index docs, reconcile Week-1 notes vs JD
02_quality_gates/   PII scrubbing, schema + domain gates, RBAC views
03_features/        feature formulas (one function, used offline and online) + feature store
04_plan_engine/     plan generation, weekly packing, schedule-event recalculation
05_orchestration/   runs stages 1-5, drift checks, SHA-256 lineage manifest
common/             paths/config, JSONL logger, storage (DuckDB / SQLite / TF-IDF search)
data/
  raw_inputs/       source JSON + two ad-hoc docs (KT note, meeting transcript)
  bronze/           ingested records, one JSONL per category
  silver/           records that passed the gates
  quarantine/       records that did not
  stores/           DuckDB OLAP, SQLite OLTP / vector / feature store
outputs/            plans v1/v2, timeline diffs, fairness + drift reports, lineage
logs/               one JSONL log per run, plus three focused sample logs
ui/                 demo GUI (stdlib http.server, no framework)
tests/              8 tests, run the whole pipeline once in setUpClass
docs/               report generator + HTML/PDF report, demo script, viva notes
brag-output/        24-second walkthrough video and the script that renders it
run_app.py          launcher (GUI / --cli / --on-demand)
launch.bat          double-click launcher on Windows
team_config.json    team names + BITS IDs — fill these in before submitting
```

## Running it

```bash
pip install -r requirements.txt   # duckdb + pydantic, that's it
python run_app.py                 # GUI at http://127.0.0.1:8765/
python run_app.py --cli           # terminal summary + all 8 tests
python run_app.py --on-demand EMP-1001
python -m unittest discover -s tests -v
```

Everything is local. No cloud keys, no server to set up.

## What the run produces

| Employee | Case | Plan | What to look at |
|---|---|---|---|
| EMP-1001 Ananya Deshmukh | New hire, JD-BE-SR v2.3 | 4 modules, 16h, W3 -> W5 after crunch | Week-1 notes surface a Jenkins lock-file quirk and a Tuesday Finance Ops CSV task that aren't in the JD. Both get pulled into MOD-OPS-UNSAID-101. |
| EMP-1002 Rohan Kulkarni | Promotion L4 -> L6, JD-STAFF-ENG v3.0 | 4 modules, 18h, W3 -> W5 | SOC2 audit + client travel in weeks 2-3. Prerequisite chain (RFC before FinOps/Alignment) survives the re-pack. |
| EMP-1003 Meera Nair | PoC shift, Java -> Databricks/RAG, JD-POC-LAKEHOUSE v1.2 | 5 modules, 25h, W5 -> W6 | P1 hotfix in weeks 2-3. Still lands inside the week-6 PoC deadline. |
| EMP-1004 Siddharth Menon | Rotational night shift, 4h/wk contract | 3 modules, 13h | Fairness ratio 1.000 — measured against the 4h shift baseline, not the 6h day-shift one. |
| EMP-1005 Kavya Iyer | Approved medical leave, weeks 2-3 | 4 modules, 16h | 0.0h scheduled during leave weeks. Fairness ratio 1.000. |
| EMP-9999 Vikram Rao | Broken on purpose | — | Quarantined. 6 gates block it (10 field violations): negative experience, null JD version, no DPDP consent, deprecated JD, 5.0 vs 1.0 panel split, no schedule feed. Aadhaar/PAN/phone/Gmail all masked in the quarantine file. |

Recalculation after a schedule event takes about a millisecond. The SLA we
set ourselves was 500ms, so there's headroom.

## Decisions worth knowing about

- **The system only recommends.** Plans start as `PENDING_MANAGER_APPROVAL`.
  Nothing auto-approves a promotion or auto-fails probation — those flags are
  hard-coded `False` in the plan output.
- **One feature function.** `03_features/transforms.py::compute_employee_features()`
  feeds both the DuckDB offline tables and the SQLite online store. There's
  no second copy of the formulas in SQL, which is where skew usually creeps in.
- **Bad records stop at the gate.** Missing consent, a stale JD version, a
  statutory ID in free text, or a panel split of 2.5+ all route to
  `data/quarantine/` instead of being imputed or averaged away.
- **Versioning is just hashes.** `outputs/lineage_manifest.json` pins SHA-256
  digests of the raw inputs, the rules code, and every plan version. Rolling
  back is `rollback_plan_version()` in `05_orchestration/versioning.py`.

## Before submitting

Put real names and BITS IDs in `team_config.json`, then regenerate the report:

```bash
python docs/build_report.py
```

## Docs

- `docs/Architecture_and_Pipeline_Report.html` (+ PDF) — the full report. Generated from live outputs, so the numbers in it come from an actual run.
- `docs/Demo_Walkthrough_Script_5min.md` — presenter script, timed to ~4:30.
- `docs/Viva_and_Design_Defense_Guide.md` — why we chose what we chose, and the bugs we hit along the way.
- `brag-output/brag.mp4` — 24-second overview, rendered from the same outputs.

## Tests

`python -m unittest discover -s tests -v` — 8 tests, all passing.

1. Pass/quarantine routing, PII masking in the quarantine file
2. RBAC projections (L&D Partner and SME Assessor can't see interview/appraisal/360 fields)
3. Point-in-time guard blocks future outcome fields and post-cutoff timestamps
4. Fairness parity for night shift and leave cohorts (>= 0.95; actual 1.000)
5. Prerequisite ordering, rubrics attached, Week-1 module injected
6. Schedule-event recalculation produces v1 -> v2 diffs, prerequisites intact
7. Zero hours allocated during approved leave weeks
8. Lineage manifest hashes + plan rollback

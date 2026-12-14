# Viva notes

Short answers to the questions we expect, plus the bugs we actually hit.
Everything below refers to code in this repo — if asked, open the file.

## How we built it

Roughly in this order:

1. Boundaries first. Three journeys, four personas, and a written
   "must-not-do" list: the system drafts plans and rubrics, it never approves
   a promotion or fails probation on its own.
2. Data second. Six synthetic employees — the three main cases, a night-shift
   case and a leave case for fairness, and one record broken in as many ways
   as we could manage.
3. Gates and storage. Bronze JSONL, Pydantic schema check, domain gates,
   regex PII scrubbing, quarantine routing, DuckDB + SQLite + a TF-IDF index.
4. Features. All formulas in one function so offline and online can't diverge,
   then the point-in-time leakage guard and the fairness normalisation.
5. Plans and ops. Topological sort for prerequisites, rubric attachment,
   the crunch re-pack, drift checks, lineage hashes, tests.

## Bugs we hit

Worth mentioning — they show the code was actually run and debugged:

- `MOD-KAFKA-201` was tagged `["promotion"]` only, so Ananya (onboarding)
  never got the Kafka 101 -> 201 chain despite a clear idempotency gap.
  Adding `"onboarding"` to its track tags fixed it.
- SQLite connections weren't being closed. `with sqlite3.connect(...)`
  commits but doesn't close the handle, so unittest filled up with
  `ResourceWarning`s. Wrapping in `contextlib.closing(...)` cleared them.
- Two tests assumed `timeline_diffs.json` and `fairness_parity_report.json`
  were dicts keyed by employee. They're lists. Reading the actual output
  fixed the assertions.

## Decisions, and what we rejected

**Storage: DuckDB + SQLite + TF-IDF in SQLite, all local.**
Rejected Databricks/Snowflake/Pinecone/Airflow. The assignment has to run on
an evaluator's laptop with no cloud credentials, and this keeps the archive
small. The layers still map 1:1 to production equivalents (DuckDB -> warehouse,
SQLite OLTP -> Postgres, TF-IDF -> pgvector) if anyone asks.

**PII scrubbing: deterministic regex, before Silver.**
Rejected an LLM-based redactor. Sending raw Aadhaar/PAN values to an external
API to get them removed would defeat the point under DPDP data minimisation.
Regex is fast, auditable, and the same input always gives the same output.

**Quarantine: hard block, not warn-and-impute.**
Missing consent, a stale or missing JD version, statutory IDs in free text,
a missing schedule feed, or a panel spread of 2.5+ all block. Averaging a
5.0 and a 1.0 interviewer score, or guessing a JD version, would silently
corrupt every downstream plan. Minor contact details in free text are the
one exception — masked with a warning, record still passes.

**Feature store: one Python function, two stores.**
Rejected Feast + Redis, and rejected separate SQL/Python implementations.
Two implementations of the same formula is exactly how training-serving skew
happens. One function writing to both DuckDB and SQLite removes the problem
structurally. (We originally also asserted offline == online numerically;
that check was meaningless once both sides called the same function, so it
came out.)

**Fairness: normalise by shift baseline, exclude leave weeks.**
Rejected raw weekly hours as a capacity signal. A night-shift engineer on a
4h/week contract and someone on approved leave both look "low capacity" on
raw hours. Dividing by the cohort baseline puts both at 1.000, and leave
weeks extend the effective window instead of inflating urgency.

**Plans: topological sort + TF-IDF retrieval, no LLM generation.**
Rejected LLM-generated plans. A model can hallucinate a module ID or invert
a prerequisite order when the timeline shifts; Kahn's algorithm can't.
Retrieval is only used to surface supporting KT/JD context, not to decide
the sequence.

**Versioning: SHA-256 manifest + versioned rows in SQLite.**
Rejected MLflow and Git-LFS. One JSON file pins every input, rules file and
plan version, and rollback is a status update on the existing row.

## Likely questions

**How do you know there's no training-serving skew?**
Both stores are written from a single call to `compute_employee_features()`
in `03_features/transforms.py`. There's no second implementation to diverge.

**How is leakage prevented?**
`assert_point_in_time_safe()` runs before any feature is computed. It blocks
a deny-list of future outcome fields (`promotion_outcome`,
`post_training_score`, `probation_result`, `poc_final_outcome`, …) and
rejects any record with `event_ts > as_of_ts`. Test 3 covers both.

**How are Week-1 "unsaid" expectations handled without rewriting the JD?**
Stage 1 keyword-matches Week-1 notes, PoC briefs and linked KT docs against
the JD's `required_skills`. Anything not in the JD is tagged
`unsaid_delta_not_in_jd` with its source, kept separate from the JD, and
injected into the plan as a module (e.g. `MOD-OPS-UNSAID-101` for Ananya).
It also raises a drift alert suggesting the JD be updated at its next review.

**Where does DPDP actually show up in code?**
Three places: the consent gate blocks records with
`consent_dpdp_granted = false`; Aadhaar/PAN/phone/personal email are masked
before Silver and never reach OLAP; and `apply_rbac_view()` filters fields
per role — L&D Partner and SME Assessor can't see interview notes, appraisal
history or 360 comments — with every decision written to `access_audit_log`.
Calendar feeds only carry numeric hours and load tags, never leave reasons.

**A crunch hits mid-plan. Can a prerequisite break?**
No. `apply_schedule_change_event()` only touches non-leave slots in the
affected weeks, re-packs in topological order with a floor of
`start_week >= prereq.end_week`, then runs `assert_prerequisites_preserved()`
and fails loudly if it's violated. Version bumps 1 -> 2 and the diff is
saved. Takes ~1ms.

**How much of this was AI?**
We used a gated workflow: the team set the boundaries, picked the stack,
wrote the gate/fairness/leakage rules, and reviewed each stage. AI helped
draft the synthetic fixtures, boilerplate, and report tables. The bugs above
came out of running it, which is how we know the tests mean something.
Details are in the Decision Log and AI Contribution Log in the report appendix.

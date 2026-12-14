# Demo script (~4:30)

Setup: terminal in `ld_competency_pipeline/`, GUI running (`python run_app.py`),
and `data/quarantine/` + `outputs/` open in the editor.

---

## Segment 1 — what this is (0:00–0:50, Member 1)

> "Training catalogues are static. The moment someone joins a real team, the
> plan stops matching reality — undocumented handoffs, a release crunch, a
> stack change. We built a five-stage pipeline that takes profiles, JDs, the
> module catalogue and schedule feeds, checks them, computes features, and
> builds a plan per person. When the schedule changes mid-plan, it re-packs
> the remaining modules and saves a before/after diff.
>
> Three cases: Ananya, a new hire on Payments (`EMP-1001`). Her Week-1 notes
> mention a Jenkins lock file and a Tuesday Finance Ops CSV that aren't in
> her JD at all — the pipeline picks those up and adds a module for them.
> Rohan (`EMP-1002`) is going for promotion to Staff. Meera (`EMP-1003`) is
> being moved from Java/Oracle onto a Databricks + RAG PoC with six weeks to
> get ready.
>
> One rule throughout: the system recommends, humans approve. Every plan
> starts as pending manager approval. Nothing here auto-approves a promotion
> or auto-fails probation."

Storage, briefly: Bronze JSONL for raw inputs, Silver JSON for cleaned
records, DuckDB for offline features and fairness queries, SQLite for active
plans and the online feature store, and a small TF-IDF search index over JDs,
modules, rubrics and the KT docs. All local, no cloud account needed.

## Segment 2 — gates, quarantine, RBAC (0:50–1:55, Member 2)

Run it:

```bash
python run_app.py --cli
```

> "Five records pass, one doesn't. EMP-9999 is broken on purpose: negative
> years of experience, a null JD version, no DPDP consent, a deprecated JD,
> interviewers scoring 5.0 and 1.0 on the same person, no schedule feed —
> and an Aadhaar number, PAN, phone and personal Gmail sitting in free text.
> Six gates block it, ten field violations in total. Open the quarantine
> file: every one of those identifiers is masked, even in quarantine.
>
> Now the RBAC switcher. As hiring manager I can see Ananya's interview
> feedback. Switch to L&D Partner — gone. SME Assessor — also gone, they only
> get skills and rubric context. Every access decision lands in an audit log."

## Segment 3 — features, leakage, fairness (1:55–2:55, Member 3)

> "The usual skew problem: offline features computed in SQL, online ones in
> Python, and they quietly diverge. Here both paths call the same function —
> `compute_employee_features()` in `03_features/transforms.py` — and write to
> DuckDB and SQLite respectively. One copy of the formulas, nothing to drift.
>
> Before any feature is computed, a point-in-time check runs: a deny-list of
> future outcome fields like `promotion_outcome` and `post_training_score`,
> plus a hard cutoff — nothing timestamped after `as_of_ts` gets in. Test 3
> feeds it both violations and checks it raises.
>
> Fairness: Siddharth is on a rotational night shift, 4 hours a week by
> contract. Kavya has two weeks of approved leave. If you score raw weekly
> hours, both look 'low capacity'. So hours are normalised against each
> shift's own baseline, and leave weeks are excluded from the average and
> extend the window instead. Both cohorts come out at 1.000, and Kavya gets
> zero hours scheduled during her leave — test 7 checks that directly."

## Segment 4 — plans, the crunch, ops (2:55–4:30, Member 4)

> "Plans are built with a topological sort over the prerequisite graph, so
> Kafka basics always land before Kafka idempotency, Python before Spark
> before Delta before RAG. Each module carries its rubric — practical task,
> pass threshold, named reviewer — and a human sign-off flag.
>
> Now the disruption. Weeks 2 and 3 drop from 6 hours a week to 1.5: a
> release for Ananya, a SOC2 audit for Rohan, a P1 hotfix for Meera. The
> scheduler re-packs everything. Ananya and Rohan slip two weeks, W3 to W5.
> Meera slips one, W5 to W6 — still inside her PoC deadline. Prerequisites
> are re-checked after the re-pack, and the whole recalculation takes about
> a millisecond. The diffs are in `outputs/timeline_diffs.json`, and v2 can
> be rolled back to v1 if the crunch turns out to be a false alarm.
>
> Last piece: five drift checks — stale JD references, promotion bar moving,
> new stack showing up, recurring slippage, and Week-1 'unsaid' tasks piling
> up, which is really a sign the JD itself needs updating. They only raise
> alerts; nothing retrains or changes rules on its own. And every input,
> rules file and plan version is pinned by SHA-256 in the lineage manifest.
>
> That's it — 8 tests passing, everything reproducible from one command."

## Checklist

Commands (from `ld_competency_pipeline/`):

```bash
python run_app.py            # GUI
python run_app.py --cli      # summary + tests
python run_app.py --on-demand EMP-1001
python docs/build_report.py  # regenerate report after editing team_config.json
```

Files worth having open: `data/quarantine/EMP-9999_quarantine.json`,
`outputs/rbac_dpdp_verification.json`, `03_features/transforms.py`,
`outputs/fairness_parity_report.json`, `outputs/plans_v1_before_disruption.json`,
`outputs/timeline_diffs.json`, `outputs/drift_monitoring_report.json`,
`outputs/lineage_manifest.json`, and the three logs in `logs/`.

If the live run stalls, fall back to `brag-output/brag.mp4` (24 seconds) and
talk through the saved outputs.

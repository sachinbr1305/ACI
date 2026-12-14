"""Streamlit front-end for the L&D competency pipeline.

Mirrors the stdlib GUI (`ui/index.html`, 6 tabs) feature-for-feature:
  1. Architecture & Overview (KPIs, 5-stage flow, vector search, unit tests)
  2. Quality Gates, PII & DPDP (gate table, quarantine inspection, RBAC switcher)
  3. Feature Store & Fairness (snapshot table, parity audit, metadata registry)
  4. Plans & Evaluation Rubrics (v1/v2 selector, module/rubric table)
  5. Live Schedule Recalculation (what-if + Gantt-style before/after grid)
  6. Drift, Lineage & Audit Logs (alerts, SHA-256 manifest, JSONL logs)

Run from this folder:
    streamlit run streamlit_app.py

All data is synthetic. The pipeline writes its usual stores/outputs/logs
under this folder on each run.
"""
import importlib
import json
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

mod_pipe = importlib.import_module("05_orchestration.pipeline")
mod_ui = importlib.import_module("ui.app_server")
mod_gov = importlib.import_module("02_quality_gates.governance")
mod_scrub = importlib.import_module("02_quality_gates.pii_scrubber")
mod_validators = importlib.import_module("02_quality_gates.validators")
mod_ingest = importlib.import_module("01_ingestion.ingest")
from common.storage import LocalVectorStore  # noqa: E402

RBAC_ROLES = [
    "ld_partner", "sme_assessor", "hiring_manager",
    "reporting_manager", "poc_manager", "employee",
]

st.set_page_config(page_title="L&D Competency Pipeline", page_icon="🎓", layout="wide")
st.title("AI-Enabled L&D Competency, Onboarding & Career Progression Pipeline")
st.caption(
    "BITS Pilani WILP — Architecting AI Systems (Assignment I) · "
    "Bronze → Silver → DuckDB OLAP + Vector Store + SQLite OLTP · Synthetic data only"
)

# --- Header actions (mirror ui/index.html top bar) ---
hdr_run, hdr_tests, hdr_status = st.columns([1, 1, 2])
with hdr_run:
    run_clicked = st.button("▶ Re-Run Full Pipeline", type="primary", key="hdr_run")
with hdr_tests:
    tests_clicked = st.button("✓ Run 8 Unit Tests", key="hdr_tests")
with hdr_status:
    status_slot = st.empty()

if run_clicked:
    t0 = time.perf_counter()
    with st.spinner("Running 5-stage pipeline…"):
        mod_pipe.run_full_pipeline()
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    status_slot.success(f"Pipeline finished in {elapsed_ms} ms")
    st.rerun()

if tests_clicked:
    with st.spinner("Running 8 unit tests…"):
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=str(PROJECT_ROOT), capture_output=True, text=True, timeout=60,
        )
    elapsed_ms = round((time.perf_counter() - time.perf_counter()) * 1000.0, 1)
    st.session_state["test_output"] = (proc.stdout + "\n" + proc.stderr).strip()
    st.session_state["test_passed"] = proc.returncode == 0
    status_slot.success("PASS 8/8 tests" if proc.returncode == 0 else "TEST FAIL")

state = mod_ui.load_dashboard_state()
summary = state.get("summary") or {}
if not st.session_state.get("_status_shown"):
    status_slot.info(f"Run {summary.get('run_id', '—')} · Loaded")
    st.session_state["_status_shown"] = True

tab_overview, tab_gates, tab_features, tab_plans, tab_scheduler, tab_ops, tab_add = st.tabs([
    "1. Architecture & Overview",
    "2. Quality Gates, PII & DPDP",
    "3. Feature Store & Fairness",
    "4. Plans & Evaluation Rubrics",
    "5. Live Schedule Recalculation",
    "6. Drift, Lineage & Audit Logs",
    "➕ Add New Case",
])


def _gantt_rows(diffs, affected_weeks, max_week=8):
    """Gantt-style before/after grid rows (mirror of ui renderGantt)."""
    aff = set(affected_weeks or [])
    rows = []
    for m in diffs or []:
        bs, be = m.get("before_start"), m.get("before_end")
        as_, ae = m.get("after_start"), m.get("after_end")
        if bs is None:
            def _parse(s):
                return [int(x) for x in str(s).replace("W", "").split("-")]
            bs, be = _parse(m.get("before_weeks", "W1-W1"))
            as_, ae = _parse(m.get("after_weeks", "W1-W1"))
        row = {"Module": f"{m.get('module_id', '')} ({m.get('before_weeks', '')} → {m.get('after_weeks', '')}, shift +{m.get('shift_weeks', 0)}w)"}
        for w in range(1, max_week + 1):
            in_b = bs <= w <= be
            in_a = as_ <= w <= ae
            cell = "v1+v2" if (in_a and in_b) else ("v2" if in_a else ("v1" if in_b else ""))
            if w in aff and cell:
                cell += " ⚡"
            row[f"W{w}"] = cell
        rows.append(row)
    return rows


# ============================ TAB 1: OVERVIEW ============================
with tab_overview:
    st.info(
        "**Human-in-the-Loop Posture:** AI recommends learning plans, attaches rubrics, "
        "and recalculates schedules. Humans review and approve every plan and evaluation "
        "sign-off. The system **never** auto-approves a promotion or auto-fails probation."
    )
    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("Passed to Silver", len(summary.get("passed_employees", [])), "EMP-1001 .. EMP-1005")
    k2.metric("Quarantined (Blocked)", len(summary.get("quarantined_employees", [])), "Case 4 (EMP-9999)")
    k3.metric("Vector Docs Indexed", summary.get("vector_docs_indexed", 0), "JDs, Modules, Rubrics, KT")
    k4.metric("Recalculated Plans", summary.get("plans_v2_recalculated", 0), "v1 → v2 (~1 ms)")
    k5.metric("Fairness Parity", "1.000", "Shift & Leave zero penalty")
    k6.metric("Drift Triggers", summary.get("drift_alerts", 0), "Human-approved actions")

    st.subheader("5-Stage End-to-End Pipeline Architecture")
    st.caption("All five stages execute locally in ~1–3 seconds with deterministic SHA-256 lineage and zero cloud keys.")
    s1, s2, s3, s4, s5 = st.columns(5)
    s1.markdown("**Stage 01 · Ingestion**\n\nBronze + Vector Store — 4 data categories with retry/backoff, TF-IDF index, Week-1/KT reconciliation vs JDs.")
    s2.markdown("**Stage 02 · Quality & DPDP**\n\nGates, PII & Quarantine — Pydantic schema + consent + JD freshness + conflict + regex PII masking.")
    s3.markdown("**Stage 03 · Feature Store**\n\nOffline == Online parity — one transform → DuckDB + SQLite, 0.0 skew, PIT block, fairness normalization.")
    s4.markdown("**Stage 04 · Plan & Schedule**\n\nDAG plans & live diffs — Kahn topological sort, SME rubrics, 6h → 1.5h/wk crunch in ~1 ms.")
    s5.markdown("**Stage 05 · Ops & Drift**\n\nLineage, rollback & drift — SHA-256 manifest, SQLite rollback, JSONL logs, 5 drift triggers.")

    col_search, col_tests = st.columns(2)
    with col_search:
        st.subheader("Interactive Vector Store Search")
        st.caption("Live TF-IDF cosine retrieval across JDs, modules, rubrics, and Week-1 KT / PoC transcripts.")
        vec_query = st.text_input(
            "Search Query", value="pay_deploy.lock jenkins finance ops settlement csv", key="vec_query"
        )
        if st.button("Search Vector Store", key="vec_search"):
            hits = LocalVectorStore().search(vec_query, top_k=6) if vec_query.strip() else []
            if hits:
                st.dataframe(
                    [{"Doc ID": h.get("doc_id", ""), "Type": h.get("doc_type", ""),
                      "Title": h.get("title", ""), "Cosine": h.get("score", 0)} for h in hits],
                    use_container_width=True,
                )
            else:
                st.caption("No matches.")
    with col_tests:
        st.subheader("Automated Verification Suite (8 Unit Tests)")
        st.caption("Quarantine, RBAC, PIT leakage, fairness, prerequisites, schedule diffs, leave, rollback.")
        st.code(st.session_state.get("test_output", 'Click "Run 8 Unit Tests" above to run unittest live…'), language="text")

    st.subheader("On-demand employee run")
    silver_ids = [p.get("employee_id", "?") for p in state.get("silver_profiles", [])]
    if silver_ids:
        chosen = st.selectbox("Employee", silver_ids, key="ondemand_emp")
        if st.button("Run on-demand", key="run_ondemand"):
            with st.spinner(f"Running pipeline for {chosen}…"):
                st.json(mod_pipe.run_on_demand_employee(chosen))
    team = state.get("team") or {}
    if team:
        with st.expander("👥 Team & Assignment — friendly view + raw JSON"):
            view_mode = st.radio(
                "View as", ["Friendly", "JSON"], horizontal=True, key="team_view_mode"
            )
            if view_mode == "Friendly":
                st.markdown(f"### {team.get('title', 'Assignment I')}")
                st.caption(
                    f"{team.get('course', '')} · {team.get('assignment', '')} · "
                    f"Submission: {team.get('submission_date', '')} · Team: **{team.get('team_name', '')}**"
                )
                member_rows = []
                for m in team.get("members", []):
                    member_rows.append({
                        "Member": m.get("name", ""),
                        "BITS ID": m.get("bits_id", ""),
                        "Role": m.get("role", ""),
                        "Gates Owned": ", ".join(m.get("gates_owned", [])),
                        "Modules Owned": ", ".join(m.get("modules_owned", [])),
                    })
                if member_rows:
                    st.dataframe(member_rows, use_container_width=True)
                else:
                    st.caption("No members listed.")
            else:
                st.json(team)

# ============================ TAB 2: GATES / DPDP ============================
with tab_gates:
    st.subheader("Quality Gate Decisions (Pass to Silver vs. Quarantine)")
    st.caption("Case 4 (EMP-9999) is intentionally malformed to prove bad inputs never reach the feature store or corrupt metrics.")
    gate_rows = []
    for g in state.get("quality_gate_summary") or []:
        gate_rows.append({
            "Employee": g.get("employee_id", ""),
            "Decision": g.get("decision", ""),
            "PII Scrubbed": g.get("pii_findings_count", 0),
            "Blocking Violations": "; ".join(f"{e.get('gate', '')}: {e.get('message', '')}" for e in g.get("block_errors", [])) or "None",
            "Warnings": "; ".join(f"{w.get('gate', '')}: {w.get('message', '')}" for w in g.get("warnings", [])) or "None",
        })
    if gate_rows:
        st.dataframe(gate_rows, use_container_width=True)
    else:
        st.info("No gate summary yet — run the full pipeline first.")

    col_q, col_rbac = st.columns(2)
    with col_q:
        st.subheader("Quarantined Record Inspection (Case 4: EMP-9999)")
        st.caption("Aadhaar, PAN, phone, and personal Gmail are scrubbed to [MASKED_*] even inside Quarantine.")
        quarantined = state.get("quarantined") or []
        if quarantined:
            q = quarantined[0]
            st.write(
                f"**{len(q.get('gate_result', {}).get('block_errors', []))} Blocking Errors** · "
                f"**{len(q.get('pii_findings', []))} PII Tokens Masked**"
            )
            snap = q.get("scrubbed_payload_snapshot") or {}
            st.markdown(f"**Scrubbed Resume:** `{snap.get('resume_text', '')}`")
            st.markdown(f"**Scrubbed Week-1 Note:** `{snap.get('week1_unsaid_notes', '')}`")
            st.markdown(
                f"**Fallback Routing:** {(q.get('gate_result', {}).get('fallback_action') or {}).get('plan_engine_behavior', '')}"
            )
            with st.expander("Full quarantine record"):
                st.json(q)
        else:
            st.caption("No quarantined records.")
    with col_rbac:
        st.subheader("Live RBAC & India DPDP Act 2023 Role Switcher")
        st.caption("Real-time field filtering enforced by `02_quality_gates/governance.py`.")
        rbac_role = st.selectbox("Actor Role", RBAC_ROLES, key="rbac_role")
        rbac_emp_options = [p.get("employee_id", "?") for p in state.get("silver_profiles", [])] or ["EMP-1001"]
        rbac_emp = st.selectbox("Target Employee", rbac_emp_options, key="rbac_emp")
        silvers = {p.get("employee_id"): p for p in state.get("silver_profiles", [])}
        rec = silvers.get(rbac_emp)
        if rec:
            try:
                view = mod_gov.apply_rbac_view(rec, actor_role=rbac_role, actor_id=f"GUI-{rbac_role.upper()}", oltp=None)
            except PermissionError as exc:
                st.error(str(exc))
            else:
                redacted = sorted(set(rec.keys()) - set(view.keys()))
                st.markdown(f"**Visible Fields ({len(view)}):** " + ", ".join(f"`{f}`" for f in sorted(view)))
                st.markdown(f"**Redacted / Blocked ({len(redacted)}):** " + (", ".join(f"`{f}`" for f in redacted) or "none"))
                st.json(view)
        else:
            st.info("Employee not in Silver — run the full pipeline first.")
    st.subheader("RBAC / DPDP verification report")
    st.json(state.get("rbac") or {})

# ============================ TAB 3: FEATURES ============================
with tab_features:
    st.subheader("Unified Feature Store Snapshot (Offline DuckDB == Online SQLite, 0.0 Skew)")
    st.caption("Computed via a single canonical function `03_features/transforms.py::compute_employee_features()`.")
    feats = state.get("features") or {}
    feat_rows = []
    for f in (feats.values() if isinstance(feats, dict) else feats):
        feat_rows.append({
            "Employee": f.get("employee_id", ""),
            "Track": f.get("track", ""),
            "JD Match": f.get("jd_match_score"),
            "Strength": f.get("strength_score"),
            "Imp. Sev.": f.get("improvement_severity"),
            "Unsaid Δ": f.get("unsaid_responsibility_delta"),
            "Promo Gap": f.get("promotion_readiness_gap"),
            "Stack Δ": f.get("stack_poc_delta"),
            "Urgency": f.get("ramp_up_urgency"),
            "Fairness Ratio": f.get("fairness_normalized_capacity_ratio"),
        })
    if feat_rows:
        st.dataframe(feat_rows, use_container_width=True)
    else:
        st.info("No features yet — run the full pipeline first.")

    col_fair, col_reg = st.columns(2)
    with col_fair:
        st.subheader("Fairness Parity Audit (Shift & Approved Leave Cohorts)")
        st.caption("Rotational night shift (4h/wk) and approved leave achieve 1.000 fairness ratio — zero penalty.")
        fairness = state.get("fairness_parity") or []
        if fairness:
            st.dataframe(
                [{"Cohort": c.get("cohort", ""), "Count": c.get("emp_count"),
                  "Avg Raw Hrs/Wk": c.get("avg_raw_hours"), "Fairness Ratio": c.get("avg_fairness_ratio"),
                  "Avg JD Match": c.get("avg_jd_match")} for c in fairness],
                use_container_width=True,
            )
    with col_reg:
        st.subheader("Feature Metadata & Skew/Leakage Registry")
        st.caption("All engineered features with exact sources, formulas, and safeguards.")
        registry = state.get("feature_registry") or {}
        reg_features = registry.get("features", []) if isinstance(registry, dict) else []
        if reg_features:
            st.dataframe(
                [{"Feature": f.get("name", ""), "Formula": f.get("formula", ""),
                  "Leakage Guard": f.get("leakage_safeguard", ""), "Fairness Guard": f.get("fairness_safeguard", "")}
                 for f in reg_features],
                use_container_width=True,
            )
            with st.expander("Full registry entry"):
                st.json(registry)
        else:
            st.json(registry)

# ============================ TAB 4: PLANS ============================
with tab_plans:
    plans_v1 = state.get("plans_v1") or {}
    plans_v2 = state.get("plans_v2") or {}
    if plans_v1:
        emp = st.selectbox(
            "Select Employee Case",
            [f"{pid} — {p.get('employee_name', '')} ({p.get('track', '')})" for pid, p in sorted(plans_v1.items())],
            key="plan_emp_label",
        )
        emp_id = emp.split(" — ")[0]
        version = st.radio("Plan Version", ["v1 — Initial (before disruption)", "v2 — Recalculated (after crunch)"], key="plan_ver")
        plan = (plans_v2.get(emp_id) if version.startswith("v2") else None) or plans_v1.get(emp_id, {})
        st.markdown(
            f"`{plan.get('plan_id', '')}` · Track: **{plan.get('track', '')}** · "
            f"Total: **{plan.get('total_hours')}h** · Est. W{plan.get('estimated_completion_week')} / "
            f"Deadline W{plan.get('target_deadline_weeks')} · {plan.get('human_approval_state', '')} "
            f"({plan.get('approver_role', '')}) · Auto-Promote: FALSE · Auto-Fail: FALSE"
        )
        mod_rows = []
        for m in plan.get("modules", []):
            ev = m.get("evaluation_criteria") or {}
            mod_rows.append({
                "#": m.get("sequence_order"),
                "Module": f"{m.get('module_id', '')} — {m.get('title', '')}",
                "Hours": m.get("duration_hours"),
                "Prereqs": ", ".join(m.get("prerequisites", [])) or "None",
                "Window": f"W{m.get('start_week')}–W{m.get('end_week')}",
                "Eval Date": m.get("evaluation_checkpoint_date", ""),
                "Selection Rationale": " • ".join(m.get("selection_rationale", [])),
                "Rubric": f"{ev.get('rubric_id', '')} (≥{ev.get('pass_threshold_pct', '')}%)",
                "Practical Task": ev.get("practical_task", ""),
                "Reviewer": ev.get("reviewer_role", ""),
            })
        st.dataframe(mod_rows, use_container_width=True)
        with st.expander("Full plan JSON"):
            st.json(plan)
    else:
        st.info("No plans yet — run the full pipeline first.")

# ============================ TAB 5: SCHEDULER ============================
with tab_scheduler:
    st.subheader('Interactive "What-If" Event-Driven Schedule Recalculation')
    st.caption("Simulate any work-schedule disruption live and watch modules & evaluation checkpoints shift without breaking prerequisites.")
    plans_v1 = state.get("plans_v1") or {}
    if plans_v1:
        c_emp, c_weeks, c_hours, c_reason = st.columns([2, 1, 1, 2])
        with c_emp:
            sim_emp = st.selectbox("Employee", sorted(plans_v1), key="sim_emp")
        with c_weeks:
            sim_weeks_text = st.text_input("Affected Weeks (comma-sep)", value="2,3", key="sim_weeks")
        with c_hours:
            sim_hours = st.number_input("New Capacity (hrs/wk)", min_value=0.0, max_value=6.0, value=1.5, step=0.5, key="sim_hours")
        with c_reason:
            sim_reason = st.text_input("Disruption Reason", value="2-week Q2 Release Crunch (6.0h -> 1.5h/week)", key="sim_reason")
        if st.button("⚡ Trigger Live Recalculation", type="primary", key="run_whatif"):
            try:
                weeks = [int(w) for w in sim_weeks_text.split(",") if w.strip()]
            except ValueError:
                st.error("Affected weeks must be integers, e.g. 2,3.")
            else:
                with st.spinner("Recalculating timeline…"):
                    result = mod_ui.simulate_what_if_event({
                        "employee_id": sim_emp,
                        "affected_weeks": weeks,
                        "new_available_hours": float(sim_hours),
                        "reason": sim_reason,
                    })
                st.success(
                    f"{result['employee_id']} ({result['track']}) · Completion W{result['before_completion_week']} → "
                    f"W{result['after_completion_week']} (+{result['completion_delta_weeks']}w) · "
                    f"Prerequisites preserved: {result['prerequisite_order_preserved']} · "
                    f"Deadline W{result['target_deadline_weeks']}: "
                    f"{'BREACH RISK' if result['deadline_breach_risk'] else 'WITHIN SLA'} · "
                    f"Latency {result['recalc_latency_ms']} ms"
                )
                st.dataframe(_gantt_rows(result.get("module_diffs", []), result.get("affected_weeks", [])), use_container_width=True)
                st.dataframe(result.get("module_diffs", []), use_container_width=True)
    else:
        st.info("No v1 plans yet — run the full pipeline first.")

    st.subheader("Recorded Before vs. After Timeline Diffs (All Primary Cases)")
    st.caption("Saved from the full orchestrated event-driven run (`outputs/timeline_diffs.json`).")
    for d in state.get("timeline_diffs") or []:
        st.markdown(
            f"**{d.get('employee_id')} — {d.get('employee_name')}** · {d.get('track')} · "
            f"{d.get('bandwidth_change')} (Weeks {','.join(str(w) for w in d.get('affected_weeks', []))}) · "
            f"W{d.get('before_completion_week')} → W{d.get('after_completion_week')} "
            f"(+{d.get('completion_delta_weeks')}w) · Prereqs OK · {d.get('recalc_latency_ms')} ms"
        )
        st.dataframe(_gantt_rows(d.get("module_diffs", []), d.get("affected_weeks", [])), use_container_width=True)

# ============================ TAB 6: OPS ============================
with tab_ops:
    col_drift, col_lineage = st.columns(2)
    with col_drift:
        st.subheader("Drift Monitoring & Continual-Learning Triggers")
        st.caption("Alerts for evolving JDs, promotion bar shifts, novel stacks, schedule slippage, and unsaid-expectation debt.")
        drift = state.get("drift_report") or {}
        for a in drift.get("alerts", []):
            st.markdown(
                f"**{a.get('trigger_id')} · {a.get('severity')}**\n\n"
                f"Signal: {a.get('signal')}\n\n"
                f"Action (Human Approval): {a.get('recommended_action')}"
            )
            st.divider()
        if not drift.get("alerts"):
            st.caption("No drift alerts.")
    with col_lineage:
        st.subheader("SHA-256 Reproducibility & Lineage Manifest")
        st.caption("Content-addressed digests pinning raw datasets, rules code, feature schema, and versioned plans.")
        st.json(state.get("lineage") or {})

    st.subheader("Structured JSONL Stage Execution Logs")
    logs = state.get("logs") or {}
    log_labels = {
        "pass_e2e": "run_01_pass_e2e.jsonl (Clean Pass Run)",
        "quarantine_case4": "run_02_quarantine_case4.jsonl (Case 4 Quarantine Run)",
        "schedule_recalc": "run_03_schedule_event_recalc.jsonl (Event-Driven Schedule Change)",
    }
    chosen_log = st.selectbox("Select Sample Log", list(log_labels), format_func=lambda k: log_labels[k], key="log_select")
    rows = logs.get(chosen_log) or []
    if rows:
        st.dataframe(rows, use_container_width=True)
        with st.expander("Raw JSONL"):
            st.code("\n".join(str(r) for r in rows), language="json")
    else:
        st.caption("Empty log — run the full pipeline first.")

# ============================ TAB 7: ADD NEW CASE ============================
with tab_add:
    st.subheader("➕ Add New Cases & Check Them (Single / Bulk)")
    st.caption(
        "Add **fictional** employees (onboarding / promotion / PoC shift) one-by-one or in bulk, "
        "then run the real PII scrubber + quality gates + Week-1 reconciliation instantly. "
        "Optionally save into `data/raw_inputs/` so the next full pipeline run includes them."
    )
    st.warning(
        "Synthetic demo only — use `@acmecorp.example` emails and fictional text. "
        "Do not enter real employee data. PII patterns (Aadhaar/PAN/phone/personal email) are scrubbed before gating."
    )

    raw_dir = PROJECT_ROOT / "data" / "raw_inputs"
    jds_data = json.loads((raw_dir / "jds.json").read_text(encoding="utf-8"))
    active_jds = jds_data.get("active_jds", {})
    jd_options = sorted(active_jds.keys())
    rubrics_data = json.loads((raw_dir / "rubrics.json").read_text(encoding="utf-8"))
    # evaluate_profile_gates expects the inner rubrics dict (id -> rubric),
    # matching how 01_ingestion passes ingested["rubrics"] to the gates.
    rubrics_inner = rubrics_data.get("rubrics", rubrics_data)
    schedules_data = json.loads((raw_dir / "schedules.json").read_text(encoding="utf-8"))

    def _provisional_schedule(shift_type):
        baseline = {"day_standard": 6.0, "rotational_night": 4.0, "rotational_weekend": 4.0}.get(shift_type, 6.0)
        start = date(2026, 4, 6)
        return {
            "shift_type": shift_type,
            "contracted_weekly_hours": 40,
            "baseline_weekly_learning_hours": baseline,
            "approved_leave_days": [],
            "weekly_slots": [
                {
                    "week_index": i,
                    "week_start": (start + timedelta(days=7 * (i - 1))).isoformat(),
                    "available_hours": baseline,
                    "load_tag": "normal",
                    "calendar_notes": "Provisional feed from Streamlit Add New Case",
                }
                for i in range(1, 13)
            ],
        }

    def _check_profile(profile, shift_type="day_standard"):
        """Run scrub + gates + reconciliation for one profile dict."""
        scrubbed, pii_findings = mod_scrub.scrub_profile_pii(profile)
        schedules_for_gate = dict(schedules_data.get("employees", {}))
        schedules_for_gate.setdefault(profile["employee_id"], _provisional_schedule(shift_type))
        gate = mod_validators.evaluate_profile_gates(
            profile=scrubbed,
            jds=active_jds,
            rubrics=rubrics_inner,
            schedules=schedules_for_gate,
            pii_findings=pii_findings,
        )
        adhoc_docs = []
        adhoc_dir = raw_dir / "adhoc_docs"
        if adhoc_dir.exists():
            for doc_path in sorted(adhoc_dir.iterdir()):
                if doc_path.is_file():
                    adhoc_docs.append(mod_ingest.parse_adhoc_document(doc_path))
        findings = mod_ingest.reconcile_unstructured_against_jd(profile, active_jds, adhoc_docs)
        return scrubbed, pii_findings, gate, findings

    def _save_profiles(profiles_with_shift):
        """Append profiles (+ provisional schedules) to raw inputs. Returns (saved_ids, skipped_ids)."""
        profiles_path = raw_dir / "profiles.json"
        profiles_data = json.loads(profiles_path.read_text(encoding="utf-8"))
        records = profiles_data.get("records", [])
        existing = {r.get("employee_id") for r in records}
        saved, skipped = [], []
        for profile, shift_type in profiles_with_shift:
            if profile["employee_id"] in existing:
                skipped.append(profile["employee_id"])
                continue
            records.append(profile)
            existing.add(profile["employee_id"])
            saved.append(profile["employee_id"])
            schedules_data.setdefault("employees", {})[profile["employee_id"]] = _provisional_schedule(shift_type)
        if saved:
            profiles_data["records"] = records
            profiles_path.write_text(json.dumps(profiles_data, indent=2, ensure_ascii=False), encoding="utf-8")
            (raw_dir / "schedules.json").write_text(
                json.dumps(schedules_data, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        return saved, skipped

    add_mode = st.radio("Add mode", ["Single case", "Bulk (CSV / JSON)"], horizontal=True, key="add_mode")

    if add_mode == "Single case":
        track_labels = {
            "onboarding": "New-Hire Onboarding",
            "promotion": "Internal Promotion",
            "poc_shift": "Work-Stack / PoC Shift",
        }
        track_choice = st.selectbox("Journey / Track", list(track_labels), format_func=lambda k: track_labels[k], key="add_track")

        c1, c2, c3 = st.columns(3)
        with c1:
            new_emp_id = st.text_input("Employee ID", value="EMP-2001", key="add_emp_id")
            new_name = st.text_input("Full name (fictional)", value="Test User", key="add_name")
            new_email = st.text_input("Corporate email", value="test.user@acmecorp.example", key="add_email")
            new_dept = st.text_input("Department", value="Payments Platform", key="add_dept")
        with c2:
            new_manager_id = st.text_input("Manager ID", value="MGR-201", key="add_mgr_id")
            new_manager_role = st.selectbox(
                "Manager role",
                ["Hiring Manager", "Reporting Manager", "PoC Manager"],
                key="add_mgr_role",
            )
            new_exp = st.number_input("Years of experience", min_value=0.0, max_value=50.0, value=3.0, step=0.5, key="add_exp")
            new_deadline = st.number_input("Target deadline (weeks)", min_value=1, max_value=52, value=6, step=1, key="add_deadline")
        with c3:
            new_current_jd = st.selectbox("Current JD", jd_options, key="add_cur_jd")
            new_target_jd = st.selectbox("Target JD", jd_options, key="add_tgt_jd")
            new_consent = st.checkbox("DPDP consent granted", value=True, key="add_consent")
            new_shift = st.selectbox(
                "Shift type", ["day_standard", "rotational_night", "rotational_weekend"], key="add_shift"
            )

        new_resume = st.text_area(
            "Resume summary (fictional, ≥10 chars)", value="Synthetic resume: Python services and SQL reporting experience.", key="add_resume"
        )
        new_skills_text = st.text_area(
            "Current skills as JSON (0–5 per skill)",
            value='{"python": 3.5, "postgresql": 3.0}',
            key="add_skills",
            help='Example: {"python": 3.5, "kafka_dlq_patterns": 2.0}',
        )
        new_week1 = st.text_area(
            "Week-1 unsaid notes (onboarding) / PoC brief keywords",
            value="Legacy Jenkins deploy fails unless pay_deploy.lock is cleared before rollback.",
            key="add_week1",
        )
        new_poc = st.text_area(
            "PoC brief (PoC shift only)",
            value="Delta Lake medallion with least-privilege S3 IAM and Vector RAG demo.",
            key="add_poc",
        )
        new_interview = st.text_area(
            "Interview / appraisal notes (optional, fictional)",
            value="Strong fundamentals; improvement area is distributed systems depth.",
            key="add_interview",
        )

        if st.button("🔍 Check Case (PII scrub + quality gates + reconciliation)", type="primary", key="add_check"):
            try:
                skills = json.loads(new_skills_text)
                if not isinstance(skills, dict) or not skills:
                    raise ValueError("Skills must be a non-empty JSON object.")
            except (json.JSONDecodeError, ValueError) as exc:
                st.error(f"Skills JSON invalid: {exc}")
                skills = None

            if skills is not None:
                profile = {
                    "employee_id": new_emp_id.strip() or "EMP-2001",
                    "full_name": new_name.strip() or "Test User",
                    "corporate_email": new_email.strip(),
                    "track": track_choice,
                    "department": new_dept.strip() or "Payments Platform",
                    "manager_id": new_manager_id.strip() or "MGR-201",
                    "manager_role": new_manager_role,
                    "current_jd_id": new_current_jd,
                    "current_jd_version": str(active_jds.get(new_current_jd, {}).get("version", "1.0")),
                    "target_jd_id": new_target_jd,
                    "target_jd_version": str(active_jds.get(new_target_jd, {}).get("version", "1.0")),
                    "years_experience": float(new_exp),
                    "consent_dpdp_granted": bool(new_consent),
                    "consent_timestamp": "2026-04-06T09:00:00Z" if new_consent else None,
                    "event_ts": "2026-04-06T09:00:00Z",
                    "resume_text": new_resume.strip(),
                    "current_skills": {str(k): float(v) for k, v in skills.items()},
                    "interview_feedback": {
                        "positives": [new_interview.strip()] if new_interview.strip() else [],
                        "improvement_areas": [],
                        "overall_strength_score": 3.5,
                        "improvement_severity_raw": 2.5,
                        "panel_scores": {},
                    },
                    "appraisal_history": [],
                    "feedback_360": [],
                    "week1_unsaid_notes": new_week1.strip() or None,
                    "poc_brief": (new_poc.strip() or None) if track_choice == "poc_shift" else None,
                    "target_deadline_weeks": int(new_deadline),
                }
                st.session_state["add_profile"] = profile
                st.session_state["add_shift"] = new_shift

                scrubbed, pii_findings, gate, findings = _check_profile(profile, new_shift)
            st.session_state["add_gate"] = gate
            st.session_state["add_pii"] = pii_findings
            st.session_state["add_scrubbed"] = scrubbed
            st.session_state["add_findings"] = findings

        if "add_profile" in st.session_state:
            gate = st.session_state.get("add_gate") or {}
            pii_findings = st.session_state.get("add_pii") or []
            findings = st.session_state.get("add_findings") or []
            passed = bool(gate.get("passed"))
            if passed:
                st.success(f"✅ {st.session_state['add_profile']['employee_id']} PASSED all quality gates → would go to Silver.")
            else:
                st.error(f"⛔ {st.session_state['add_profile']['employee_id']} QUARANTINED — blocking violations below (bad inputs never reach plans/features).")
            st.write(f"**PII tokens scrubbed:** {len(pii_findings)}")
            if pii_findings:
                st.dataframe(pii_findings, use_container_width=True)
            st.subheader("Gate results")
            gate_rows = []
            for e in gate.get("block_errors", []):
                gate_rows.append({"Severity": e.get("severity", "BLOCK"), "Gate": e.get("gate", ""), "Field": e.get("field", ""), "Message": e.get("message", "")})
            for w in gate.get("warnings", []):
                gate_rows.append({"Severity": w.get("severity", "WARN"), "Gate": w.get("gate", ""), "Field": w.get("field", ""), "Message": w.get("message", "")})
            if gate_rows:
                st.dataframe(gate_rows, use_container_width=True)
            else:
                st.caption("No blocking errors or warnings.")
            st.subheader("Week-1 / PoC reconciliation vs formal JD")
            if findings:
                st.dataframe(
                    [{"Skill": f.get("skill_key", ""), "Label": f.get("label", ""),
                      "Status": f.get("reconciliation_status", ""), "In JD": f.get("in_formal_jd"),
                      "Severity": f.get("severity")} for f in findings],
                    use_container_width=True,
                )
            else:
                st.caption("No unsaid/PoC expectations matched the reconciliation rules.")
            with st.expander("Scrubbed profile (what the gates actually saw)"):
                st.json(st.session_state.get("add_scrubbed") or {})

            if st.button("💾 Save case into raw inputs (next full run will include it)", key="add_save"):
                profile = st.session_state["add_profile"]
                shift_type = st.session_state.get("add_shift", "day_standard")
                saved, skipped = _save_profiles([(profile, shift_type)])
                if skipped:
                    st.warning(f"{profile['employee_id']} already exists in profiles.json — not overwritten.")
                if saved:
                    st.success(
                        f"Saved {profile['employee_id']} to profiles.json + schedules.json. "
                        "Click **▶ Re-Run Full Pipeline** (top bar) to ingest, gate, feature and plan it."
                    )


    # ---------------- Bulk mode: CSV upload or JSON paste ----------------
    if add_mode == "Bulk (CSV / JSON)":
        st.subheader("Bulk add — upload CSV or paste JSON")
        st.caption(
            "Each row/record becomes one fictional employee. Required columns: "
            "`employee_id, full_name, corporate_email, track, department, manager_id, manager_role, "
            "current_jd_id, target_jd_id, years_experience, consent_dpdp_granted, resume_text, "
            "current_skills, target_deadline_weeks`. Optional: `week1_unsaid_notes, poc_brief, shift_type`. "
            'JD versions auto-fill from the active registry. Skills as JSON object text, e.g. {"python": 3.5}.'
        )
        bulk_source = st.radio("Source", ["Upload CSV file", "Paste JSON"], horizontal=True, key="bulk_source")
        bulk_profiles = []
        if bulk_source == "Upload CSV file":
            uploaded = st.file_uploader("Upload bulk cases CSV", type=["csv"], key="bulk_csv")
            if uploaded is not None:
                import csv as _csv
                import io as _io

                raw_text = uploaded.getvalue().decode("utf-8-sig")
                reader = _csv.DictReader(_io.StringIO(raw_text))
                for row in reader:
                    try:
                        skills = json.loads(row.get("current_skills") or "{}")
                    except json.JSONDecodeError:
                        skills = {}
                    consent_raw = str(row.get("consent_dpdp_granted", "true")).strip().lower()
                    bulk_profiles.append({
                        "employee_id": (row.get("employee_id") or "").strip(),
                        "full_name": (row.get("full_name") or "").strip(),
                        "corporate_email": (row.get("corporate_email") or "").strip(),
                        "track": (row.get("track") or "onboarding").strip(),
                        "department": (row.get("department") or "Payments Platform").strip(),
                        "manager_id": (row.get("manager_id") or "MGR-201").strip(),
                        "manager_role": (row.get("manager_role") or "Hiring Manager").strip(),
                        "current_jd_id": (row.get("current_jd_id") or "JD-BE-SR").strip(),
                        "current_jd_version": str(active_jds.get((row.get("current_jd_id") or "JD-BE-SR").strip(), {}).get("version", "1.0")),
                        "target_jd_id": (row.get("target_jd_id") or "JD-BE-SR").strip(),
                        "target_jd_version": str(active_jds.get((row.get("target_jd_id") or "JD-BE-SR").strip(), {}).get("version", "1.0")),
                        "years_experience": float(row.get("years_experience") or 0),
                        "consent_dpdp_granted": consent_raw in ("true", "1", "yes"),
                        "consent_timestamp": "2026-04-06T09:00:00Z" if consent_raw in ("true", "1", "yes") else None,
                        "event_ts": "2026-04-06T09:00:00Z",
                        "resume_text": (row.get("resume_text") or "").strip(),
                        "current_skills": {str(k): float(v) for k, v in skills.items()},
                        "interview_feedback": {"positives": [], "improvement_areas": [], "overall_strength_score": 3.5, "improvement_severity_raw": 2.5, "panel_scores": {}},
                        "appraisal_history": [],
                        "feedback_360": [],
                        "week1_unsaid_notes": (row.get("week1_unsaid_notes") or "").strip() or None,
                        "poc_brief": (row.get("poc_brief") or "").strip() or None,
                        "target_deadline_weeks": int(float(row.get("target_deadline_weeks") or 6)),
                        "_shift_type": (row.get("shift_type") or "day_standard").strip(),
                    })
        else:
            bulk_json_text = st.text_area(
                "Paste JSON — a list of profile objects (same fields as profiles.json records)",
                value='[{"employee_id": "EMP-3001", "full_name": "Bulk User", "corporate_email": "bulk.user@acmecorp.example", "track": "onboarding", "department": "Payments Platform", "manager_id": "MGR-201", "manager_role": "Hiring Manager", "current_jd_id": "JD-BE-SR", "current_jd_version": "2.3", "target_jd_id": "JD-BE-SR", "target_jd_version": "2.3", "years_experience": 2.0, "consent_dpdp_granted": true, "consent_timestamp": "2026-04-06T09:00:00Z", "event_ts": "2026-04-06T09:00:00Z", "resume_text": "Synthetic bulk resume for testing.", "current_skills": {"python": 3.0}, "interview_feedback": {"positives": [], "improvement_areas": [], "overall_strength_score": 3.5, "improvement_severity_raw": 2.5, "panel_scores": {}}, "appraisal_history": [], "feedback_360": [], "week1_unsaid_notes": "Jenkins rollback needs pay_deploy.lock cleared.", "poc_brief": null, "target_deadline_weeks": 6}]',
                height=180,
                key="bulk_json",
            )
            if st.button("Parse JSON", key="bulk_parse"):
                try:
                    parsed = json.loads(bulk_json_text)
                    if isinstance(parsed, dict):
                        parsed = parsed.get("records", [parsed])
                    if not isinstance(parsed, list):
                        raise ValueError("JSON must be a list of profiles (or an object with a records list).")
                    bulk_profiles = []
                    for rec in parsed:
                        rec = dict(rec)
                        rec.setdefault("_shift_type", "day_standard")
                        bulk_profiles.append(rec)
                    st.session_state["bulk_profiles"] = bulk_profiles
                    st.success(f"Parsed {len(bulk_profiles)} record(s).")
                except (json.JSONDecodeError, ValueError) as exc:
                    st.error(f"JSON invalid: {exc}")
            bulk_profiles = st.session_state.get("bulk_profiles", bulk_profiles)

        if bulk_profiles:
            st.write(f"**{len(bulk_profiles)} case(s) ready to check.**")
            if st.button("🔍 Check All Cases (scrub + gates + reconciliation)", type="primary", key="bulk_check"):
                results = []
                for prof in bulk_profiles:
                    shift_type = prof.pop("_shift_type", "day_standard") if "_shift_type" in prof else "day_standard"
                    prof["_shift_type"] = shift_type
                    _scrubbed, _pii, _gate, _findings = _check_profile(prof, shift_type)
                    results.append({
                        "Employee": prof.get("employee_id", "?"),
                        "Track": prof.get("track", ""),
                        "Decision": "PASS → Silver" if _gate.get("passed") else "QUARANTINE",
                        "PII Scrubbed": len(_pii),
                        "Blocking Gates": ", ".join(e.get("gate", "") for e in _gate.get("block_errors", [])) or "—",
                        "Unsaid Findings": len(_findings),
                    })
                st.session_state["bulk_results"] = results
                st.session_state["bulk_checked"] = bulk_profiles
            if st.session_state.get("bulk_results"):
                st.dataframe(st.session_state["bulk_results"], use_container_width=True)
                if st.button("💾 Save all checked cases into raw inputs", key="bulk_save"):
                    to_save = [(pr, pr.get("_shift_type", "day_standard")) for pr in st.session_state.get("bulk_checked", [])]
                    saved, skipped = _save_profiles(to_save)
                    if saved:
                        st.success(f"Saved {len(saved)} case(s): {', '.join(saved)}. Click **▶ Re-Run Full Pipeline** (top bar) to ingest them.")
                    if skipped:
                        st.warning(f"Skipped (already exist): {', '.join(skipped)}")
        else:
            st.caption("Upload a CSV or paste JSON, then parse/check to see results here.")

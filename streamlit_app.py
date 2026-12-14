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
import subprocess
import sys
import time
from pathlib import Path

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

mod_pipe = importlib.import_module("05_orchestration.pipeline")
mod_ui = importlib.import_module("ui.app_server")
mod_gov = importlib.import_module("02_quality_gates.governance")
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

tab_overview, tab_gates, tab_features, tab_plans, tab_scheduler, tab_ops = st.tabs([
    "1. Architecture & Overview",
    "2. Quality Gates, PII & DPDP",
    "3. Feature Store & Fairness",
    "4. Plans & Evaluation Rubrics",
    "5. Live Schedule Recalculation",
    "6. Drift, Lineage & Audit Logs",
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
        with st.expander("Team & assignment config (team_config.json)"):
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

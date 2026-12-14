"""Streamlit front-end for the L&D competency pipeline (branch: feat/ld-pipeline-streamlit).

Wraps the pipeline's own stage modules (01_ingestion -> 05_orchestration)
and the stdlib GUI's data helpers (`ui.app_server.load_dashboard_state`,
`simulate_what_if_event`) in a Streamlit UI, so the pipeline runs on
Streamlit Cloud / `streamlit run` without the custom HTTP server.

Run from the repo root:
    streamlit run ld_pipeline/streamlit_app.py

All data is synthetic. The pipeline writes its usual stores/outputs/logs
under `ld_pipeline/` on each run.
"""
import importlib
import json
import sys
from pathlib import Path

import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

mod_pipe = importlib.import_module("05_orchestration.pipeline")
mod_ui = importlib.import_module("ui.app_server")
mod_gov = importlib.import_module("02_quality_gates.governance")

st.set_page_config(page_title="L&D Competency Pipeline", page_icon="≡ƒÄô", layout="wide")

st.title("AI-Enabled L&D Competency, Onboarding & Career Progression Pipeline")
st.caption(
    "Streamlit front-end over the layered pipeline (ingestion ΓåÆ quality gates ΓåÆ "
    "feature store ΓåÆ plans ΓåÆ schedule events ΓåÆ drift). Synthetic data only."
)

tab_run, tab_plans, tab_quality, tab_features, tab_whatif, tab_search = st.tabs(
    ["Run pipeline", "Plans & rubrics", "Quality & quarantine", "Features & fairness", "Schedule what-if", "Search & RBAC"]
)


def _load_state():
    return mod_ui.load_dashboard_state()


with tab_run:
    st.subheader("End-to-end pipeline run")
    st.write(
        "Runs all five stages over the synthetic raw inputs in `ld_pipeline/data/raw_inputs/` "
        "and refreshes every tab below."
    )
    if st.button("Run full pipeline", type="primary", key="run_full"):
        with st.spinner("Running ingestion ΓåÆ gates ΓåÆ features ΓåÆ plans ΓåÆ driftΓÇª"):
            summary = mod_pipe.run_full_pipeline()
        st.success(f"Run {summary.get('run_id', '')} complete.")
        st.session_state["ld_summary"] = summary
        st.rerun()
    state = _load_state()
    summary = state.get("summary") or {}
    if summary:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Passed to Silver", len(summary.get("passed_employees", [])))
        c2.metric("Quarantined", len(summary.get("quarantined_employees", [])))
        c3.metric("Vector docs indexed", summary.get("vector_docs_indexed", 0))
        c4.metric("Run ID", summary.get("run_id", "ΓÇö"))
        st.write("Passed:", ", ".join(summary.get("passed_employees", [])) or "ΓÇö")
        st.write("Quarantined:", ", ".join(summary.get("quarantined_employees", [])) or "ΓÇö")
    st.subheader("On-demand employee")
    emp_options = [p.get("employee_id", "?") for p in state.get("silver_profiles", [])]
    if emp_options:
        chosen = st.selectbox("Employee", emp_options, key="ondemand_emp")
        if st.button("Run on-demand", key="run_ondemand"):
            with st.spinner(f"Running pipeline for {chosen}ΓÇª"):
                result = mod_pipe.run_on_demand_employee(chosen)
            st.json(result)
    else:
        st.info("No Silver profiles yet ΓÇö run the full pipeline first.")

with tab_plans:
    st.subheader("Generated plans (v1 before disruption / v2 after)")
    plans_v1 = state.get("plans_v1") or {}
    plans_v2 = state.get("plans_v2") or {}
    if plans_v1:
        emp = st.selectbox("Employee plan", sorted(plans_v1), key="plan_emp")
        col1, col2 = st.columns(2)
        with col1:
            st.markdown("**v1 ΓÇö before disruption**")
            st.json(plans_v1.get(emp, {}))
        with col2:
            st.markdown("**v2 ΓÇö after disruption**")
            st.json(plans_v2.get(emp, {}))
        diffs = [d for d in (state.get("timeline_diffs") or []) if d.get("employee_id") == emp]
        if diffs:
            st.subheader("Timeline diffs")
            st.dataframe(diffs, use_container_width=True)
    else:
        st.info("No plans yet ΓÇö run the full pipeline first.")

with tab_quality:
    st.subheader("Quality gates & quarantine (Case 4 proof)")
    st.write("Gate summary (Silver):")
    st.json(state.get("quality_gate_summary") or [])
    st.subheader("Quarantined records")
    quarantined = state.get("quarantined") or []
    if quarantined:
        for q in quarantined:
            with st.expander(f"Quarantine: {q.get('employee_id', '?')}"):
                st.json(q)
    else:
        st.caption("No quarantined records.")

with tab_features:
    st.subheader("Feature store snapshot & fairness parity")
    st.write("Online features:")
    st.json(state.get("features") or {})
    st.subheader("Fairness parity by cohort")
    fairness = state.get("fairness_parity") or []
    if fairness:
        st.dataframe(fairness, use_container_width=True)
    st.subheader("Feature metadata registry")
    st.json(state.get("feature_registry") or {})
    st.subheader("Drift monitoring")
    st.json(state.get("drift_report") or {})
    st.subheader("Lineage manifest")
    st.json(state.get("lineage") or {})

with tab_whatif:
    st.subheader("Live schedule what-if (event-driven recalculation)")
    plans_v1 = state.get("plans_v1") or {}
    if plans_v1:
        emp = st.selectbox("Employee", sorted(plans_v1), key="whatif_emp")
        weeks_text = st.text_input("Affected weeks (comma-separated)", value="2,3", key="whatif_weeks")
        new_hours = st.number_input("New available hours/week", min_value=0.0, max_value=20.0, value=1.5, step=0.5, key="whatif_hours")
        reason = st.text_input("Reason", value="Live Streamlit what-if release crunch simulation", key="whatif_reason")
        if st.button("Simulate schedule event", type="primary", key="run_whatif"):
            try:
                weeks = [int(w) for w in weeks_text.split(",") if w.strip()]
            except ValueError:
                st.error("Affected weeks must be integers, e.g. 2,3.")
            else:
                with st.spinner("Recalculating timelineΓÇª"):
                    result = mod_ui.simulate_what_if_event({
                        "employee_id": emp,
                        "affected_weeks": weeks,
                        "new_available_hours": float(new_hours),
                        "reason": reason,
                    })
                st.success(
                    f"Completion W{result['before_completion_week']} ΓåÆ W{result['after_completion_week']} "
                    f"(╬ö {result['completion_delta_weeks']}wk) ┬╖ prerequisites preserved: "
                    f"{result['prerequisite_order_preserved']} ┬╖ latency {result['recalc_latency_ms']} ms"
                )
                if result.get("deadline_breach_risk"):
                    st.warning("Deadline breach risk: recalculated completion exceeds target deadline.")
                st.dataframe(result.get("module_diffs", []), use_container_width=True)
    else:
        st.info("No v1 plans yet ΓÇö run the full pipeline first.")

with tab_search:
    st.subheader("Vector search & RBAC views")
    query = st.text_input("Search JDs, modules, rubrics, ad-hoc docs", value="kafka", key="vec_query")
    if query.strip():
        try:
            from common.storage import LocalVectorStore

            store = LocalVectorStore()
            hits = store.search(query, top_k=6)
            if hits:
                st.dataframe(
                    [
                        {
                            "doc_id": h.get("doc_id", ""),
                            "type": h.get("doc_type", ""),
                            "score": h.get("score", 0),
                            "title": (h.get("metadata") or {}).get("title", ""),
                        }
                        for h in hits
                    ],
                    use_container_width=True,
                )
            else:
                st.caption("No matches.")
        except Exception as exc:  # vector store may be empty before first run
            st.caption(f"Search unavailable until the pipeline has run: {exc}")
    st.subheader("RBAC / DPDP verification")
    st.json(state.get("rbac") or {})
    st.subheader("Execution logs")
    logs = state.get("logs") or {}
    for name, rows in logs.items():
        with st.expander(f"Log: {name} ({len(rows)} lines)"):
            st.dataframe(rows, use_container_width=True) if rows else st.caption("Empty.")

import pandas as pd
import streamlit as st

from data import query

st.title("Agent runs")

runs = query(
    """
    select run_id::text, started_at, status, diagnosis->>'root_cause' as root_cause, action,
           (diagnosis->>'confidence')::float as confidence, model, tool_calls,
           cost_usd::float as cost_usd,
           extract(epoch from finished_at - started_at)::float as seconds
    from ops.agent_runs order by started_at desc limit 200
    """
)
if runs.empty:
    st.info("The agent has not run yet. Start it with `make agent`; it works on open incidents.")
    st.stop()

st.caption("Select a row to see the run.")
selection = st.dataframe(
    runs, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
    column_config={
        "cost_usd": st.column_config.NumberColumn("cost", format="$%.4f"),
        "seconds": st.column_config.NumberColumn(format="%.0f s"),
        "confidence": st.column_config.NumberColumn(format="percent"),
    },
)  # fmt: skip
chosen = runs.iloc[selection.selection.rows[0] if selection.selection.rows else 0]
run = query("select * from ops.agent_runs where run_id = %s", (chosen.run_id,)).iloc[0]

st.header(f"Run {chosen.run_id[:8]}")
tiles = st.columns([3, 2, 2, 3])
tiles[0].metric("Root cause", chosen.root_cause or "none")
tiles[1].metric("Action", run.action or "none")
tiles[2].metric("Cost", f"${chosen.cost_usd or 0:.4f}")
tiles[3].metric("Tokens in / out", f"{run.tokens_in or 0:,.0f} / {run.tokens_out or 0:,.0f}")

diagnosis_tab, trace_tab, fix_tab = st.tabs(["Diagnosis", "Step by step", "Fix and sandbox"])
with diagnosis_tab:
    if run.diagnosis:
        st.write(run.diagnosis["summary"])
        st.markdown(
            "**Affected:** " + ", ".join(f"`{o}`" for o in run.diagnosis["affected_objects"])
        )
        st.markdown("**Evidence**")
        st.dataframe(pd.DataFrame(run.diagnosis["evidence"]), hide_index=True, width="stretch")
        if run.diagnosis["runbook_steps"] and run.action != "code_fix":
            st.markdown("**Runbook**")
            st.markdown("\n".join(f"1. {step}" for step in run.diagnosis["runbook_steps"]))
    else:
        st.info(f"This run ended without a diagnosis (status: {run.status}).")
with trace_tab:
    trace = query(
        "select * from ops.agent_traces where run_id = %s order by step", (chosen.run_id,)
    )
    for step in trace.itertuples():
        icon = ":material/smart_toy:" if step.kind == "llm" else ":material/build:"
        with st.expander(f"{step.step}. {step.name} ({step.latency_ms:,} ms)", icon=icon):
            st.caption("Input")
            st.code(step.input_summary or "(empty)", language=None, wrap_lines=True)
            st.caption("Output")
            st.code(step.output_summary or "(empty)", language=None, wrap_lines=True)
with fix_tab:
    if run.sandbox_result:
        passed = run.sandbox_result["passed"]
        st.markdown(f"**{'✅ Passed' if passed else '❌ Failed'}:** {run.sandbox_result['reason']}")
        st.json(run.sandbox_result["details"], expanded=False)
    if run.patch:
        st.code(run.patch, language="diff")
    if run.pr_ref:
        st.markdown(f"**Pull request:** {run.pr_ref}")
    if not run.sandbox_result and not run.patch:
        st.info("This run did not propose a code change.")

"""Dashboard for the pipeline, its incidents, the agent and the benchmark.

Run it with `make dashboard`. It only reads; it can't change anything.
"""

import streamlit as st

st.set_page_config(
    page_title="Self-healing pipeline", page_icon=":material/healing:", layout="wide"
)

st.navigation(
    [
        st.Page("views/health.py", title="Pipeline health", icon=":material/monitor_heart:"),
        st.Page("views/incidents.py", title="Incidents", icon=":material/warning:"),
        st.Page("views/agent_runs.py", title="Agent runs", icon=":material/manage_search:"),
        st.Page("views/evaluation.py", title="Evaluation", icon=":material/fact_check:"),
    ]
).run()

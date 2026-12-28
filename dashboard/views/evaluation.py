"""Shows eval/results/, the same files the README numbers come from. Nothing is recalculated
with different rules here."""

import json
import re
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from charts import AQUA, BLUE, BLUES, INK, ORANGE, show
from healer.evaluation.report import RESULTS, rate, spread

st.title("Evaluation")

folders = sorted(p.parent for p in Path(RESULTS).glob("*/trials.jsonl"))
if not folders:
    st.info(
        "No campaign has been evaluated yet. Run `make campaign` and then "
        "`make eval CAMPAIGN=<campaign id>`."
    )
    st.stop()

folder = st.selectbox("Campaign", folders, format_func=lambda p: p.name)
lines = (folder / "trials.jsonl").read_text(encoding="utf-8").splitlines()
trials = pd.DataFrame([json.loads(line) for line in lines])
faults, controls = trials[trials.fault != "none"], trials[trials.fault == "none"]


def values(frame: pd.DataFrame, column: str) -> list:
    return [None if pd.isna(v) else v for v in frame[column]]


tiles = st.columns(3)
for tile, (label, text) in zip(
    [*tiles, *st.columns(3)],
    [
        ("Faults detected", rate(values(faults, "detected"))),
        ("Root cause correct", rate(values(faults, "diagnosis_correct"))),
        ("Fix accepted", rate(values(faults, "fix_success"))),
        ("False alarms in controls", rate(values(controls, "false_alarm"))),
        ("Detection to diagnosis", spread(values(faults, "ttdx_s"))),
        ("Cost per incident", spread(values(faults, "cost_usd"), "${:.4f}")),
    ],
    strict=True,
):
    # "9/10 (90%, ...)" and "median 46 s, p90 ... (n=52)": the first number goes in large type.
    value, note = re.fullmatch(r"([^,(]+)[,(]? ?(.*)", text).groups()
    is_median = value.startswith("median ")
    tile.metric(label, value.removeprefix("median ").strip())
    tile.caption(f"median; {note}" if is_median else note.removesuffix(")"))

st.subheader("Success by fault")
figure = go.Figure()
names = sorted(faults.fault.unique())
for label, column, color in [
    ("Detected", "detected", BLUE),
    ("Diagnosed", "diagnosis_correct", ORANGE),
    ("Fixed", "fix_success", AQUA),
]:
    known = faults[faults[column].notna()]
    if known.empty:
        continue
    grouped = known[column].astype(float).groupby(known.fault).agg(["mean", "sum", "count"])
    grouped = grouped.reindex([n for n in names if n in grouped.index])
    counts = [f"{int(r['sum'])}/{int(r['count'])}" for _, r in grouped.iterrows()]
    figure.add_bar(
        y=grouped.index, x=grouped["mean"], name=label, orientation="h", marker_color=color,
        marker_cornerradius=4, text=counts, textposition="outside", textfont_color=INK,
        cliponaxis=False, hovertemplate=f"{label}: %{{text}} (%{{x:.0%}})<extra>%{{y}}</extra>",
    )  # fmt: skip
figure.update_xaxes(range=[0, 1.08], tickformat=".0%", tickvals=[0, 0.25, 0.5, 0.75, 1])
figure.update_yaxes(categoryorder="array", categoryarray=names, autorange="reversed")
show(figure, height=90 + 75 * len(names))

left, right = st.columns(2)
with left:
    st.subheader("Actual and diagnosed causes")
    if faults.diagnosis_correct.isna().all():
        st.info("No agent ran in this campaign.")
    else:
        answers = faults.diagnosed_as.fillna("no answer")
        matrix = pd.crosstab(faults.expected_root_cause, answers)
        heatmap = go.Figure(
            go.Heatmap(
                z=matrix.values, x=matrix.columns, y=matrix.index, colorscale=BLUES, xgap=2, ygap=2,
                showscale=False, texttemplate="%{z}",
                hovertemplate="actual %{y}, diagnosed as %{x}: %{z}<extra></extra>",
            )
        )  # fmt: skip
        heatmap.update_xaxes(title="Diagnosed as", showgrid=False)
        heatmap.update_yaxes(title="Actual", showgrid=False, autorange="reversed")
        show(heatmap, height=380)
with right:
    st.subheader("LLM cost per incident")
    costs = faults.cost_usd.dropna()
    if costs.empty:
        st.info("No agent ran in this campaign.")
    else:
        histogram = go.Figure(
            go.Histogram(
                x=costs, nbinsx=20, marker_color=BLUE, marker_cornerradius=4,
                hovertemplate="$%{x}: %{y} incidents<extra></extra>",
            )
        )  # fmt: skip
        histogram.update_xaxes(tickprefix="$", title="Cost")
        histogram.update_yaxes(title="Incidents")
        show(histogram, height=380)

with st.expander("All trials"):
    st.dataframe(trials.drop(columns=["trial_id", "run_id"]), hide_index=True, width="stretch")
with st.expander("Full report, including the baselines"):
    st.markdown((folder / "summary.md").read_text(encoding="utf-8").replace("$", "\\$"))

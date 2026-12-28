from datetime import date, timedelta

import streamlit as st

from charts import STATUS_ICON
from data import query

st.title("Incidents")

known = query("select distinct check_name from ops.incidents order by 1").check_name.tolist()
filters = st.columns(3)
status = filters[0].multiselect("Status", ["open", "resolved_auto", "resolved_manual"])
checks = filters[1].multiselect("Check", known)
since = filters[2].date_input("Opened since", date.today() - timedelta(days=7))

incidents = query(
    """
    select id, severity, status, agent_status, check_name, object_ref, opened_at, resolved_at
    from ops.incidents
    where opened_at >= %(since)s and (%(all_status)s or status = any(%(status)s))
      and (%(all_checks)s or check_name = any(%(checks)s))
    order by id desc limit 500
    """,
    {
        "since": since, "status": status, "all_status": not status,
        "checks": checks, "all_checks": not checks,
    },
)  # fmt: skip
if incidents.empty:
    st.info("No incidents match these filters.")
    st.stop()

st.caption("Select a row to see its details.")
selection = st.dataframe(
    incidents, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row"
)
row = incidents.iloc[selection.selection.rows[0] if selection.selection.rows else 0]

st.header(f"Incident {row.id}: {row.check_name}")
st.write(f"`{row.object_ref}`, {row.severity} severity, {row.status}")

result = query(
    """
    select r.observed, r.expected, r.details
    from ops.incidents i join ops.check_results r on r.id = i.first_check_result_id
    where i.id = %s
    """,
    (int(row.id),),
)
if not result.empty:
    left, right = st.columns(2)
    left.markdown("**Observed**")
    left.json(result.iloc[0].observed)
    right.markdown("**Expected**")
    right.json(result.iloc[0].expected)
    if result.iloc[0].details:
        with st.expander("Details from the check"):
            st.json(result.iloc[0].details)

st.subheader("Check history around the incident")
history = query(
    """
    select created_at, status, observed::text as observed from ops.check_results
    where check_name = %(check)s and object_ref = %(object)s
      and created_at between %(opened)s - interval '1 hour' and %(opened)s + interval '1 hour'
    order by id
    """,
    {"check": row.check_name, "object": row.object_ref, "opened": row.opened_at},
)
if history.empty:
    st.info("No results are stored for this period.")
else:
    failed = int((history.status == "fail").sum())
    st.write(f"{failed} of {len(history)} results failed, from one hour before to one hour after.")
    history["status"] = history.status.map(lambda s: STATUS_ICON.get(s, s))
    st.dataframe(history, hide_index=True, width="stretch", height=240)

st.subheader("Events from that time")
st.caption("From the cleaned model: user names are hashed and IP addresses are masked.")
sample = query(
    """
    select event_ts, wiki, type, title, user_hash, is_anonymous, is_bot, bytes_changed
    from analytics.int_edits_enriched
    where event_ts between %(opened)s - interval '5 minutes' and %(opened)s
    order by event_ts desc limit 20
    """,
    {"opened": row.opened_at},
)
if sample.empty:
    st.info("No events from this period in the cleaned model.")
else:
    st.dataframe(sample, hide_index=True, width="stretch")

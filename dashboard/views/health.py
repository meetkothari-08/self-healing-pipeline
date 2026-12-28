import pandas as pd
import streamlit as st

from charts import STATUS_ICON, line, show
from data import ago, query

st.title("Pipeline health")


@st.fragment(run_every=10)
def live() -> None:
    now = query(
        """
        select (select extract(epoch from now() - max(ingested_at)) from raw.recentchange)::float
                   as data_age,
               (select count(*) from raw.recentchange
                where ingested_at > now() - interval '5 minutes') as recent,
               (select count(*) from ops.incidents where status = 'open') as open_incidents
        """
    ).iloc[0]
    beats = query(
        "select component, details, extract(epoch from now() - last_beat_at)::float as age "
        "from ops.component_heartbeats order by component"
    )
    consumer = beats[beats.component == "consumer"]
    lag = consumer.iloc[0].details.get("lag") if len(consumer) else None

    columns = st.columns(4)
    columns[0].metric("Newest row in raw", ago(now.data_age))
    columns[1].metric("Events per minute (last 5 min)", f"{now.recent / 5:,.0f}")
    columns[2].metric("Consumer lag", "unknown" if lag is None else f"{lag:,} messages")
    columns[3].metric("Open incidents", int(now.open_incidents))

    st.subheader("Events loaded per minute")
    volume = query(
        """
        select minute, count(r.raw_id) as events
        from generate_series(date_trunc('minute', now()) - interval '60 minutes',
                             date_trunc('minute', now()) - interval '1 minute',
                             interval '1 minute') as minute
        left join raw.recentchange r
               on r.ingested_at >= minute and r.ingested_at < minute + interval '1 minute'
        group by 1 order by 1
        """
    )
    show(line(volume.minute, volume.events, "events"), height=260)

    left, right = st.columns(2)
    with left:
        st.subheader("Latest check results")
        checks = query(
            """
            select distinct on (check_name, object_ref)
                   status, check_name, object_ref, observed::text as observed, created_at
            from ops.check_results where created_at > now() - interval '30 minutes'
            order by check_name, object_ref, id desc
            """
        )
        if checks.empty:
            st.info("No checks have run in the last 30 minutes.")
        else:
            # Failures first, because that is what someone opening this page looks for.
            checks = checks.sort_values("status", key=lambda s: s == "pass", kind="stable")
            checks["status"] = checks.status.map(lambda s: STATUS_ICON.get(s, s))
            st.dataframe(checks, hide_index=True, width="stretch", height=360)
    with right:
        st.subheader("Components")
        if beats.empty:
            st.info("No component has reported yet.")
        for beat in beats.itertuples():
            icon = "✅ running" if beat.age < 60 else "❌ silent"
            st.markdown(f"**{beat.component}**: {icon}, last heartbeat {ago(beat.age)}")
        st.subheader("Latest dbt runs")
        runs = query(
            """
            select run_ref, max(created_at) as finished,
                   count(*) filter (where status = 'pass') as passed,
                   count(*) filter (where status = 'fail') as failed
            from ops.check_results where check_name like 'dbt_%'
            group by run_ref order by finished desc limit 6
            """
        )
        if runs.empty:
            st.info("dbt has not run yet.")
        else:
            failed = pd.to_numeric(runs.failed)
            runs.insert(0, "status", failed.map(lambda n: STATUS_ICON["fail" if n else "pass"]))
            st.dataframe(runs, hide_index=True, width="stretch")


live()

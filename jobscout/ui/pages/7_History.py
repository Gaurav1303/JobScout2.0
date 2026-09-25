"""History: past runs, their digests and funnels."""

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from jobscout.health import board_health
from jobscout.service import FAILED, list_runs, retry_run
from jobscout.ui.common import app

st.title("History")
ctx = app()
runs = list_runs(ctx, limit=100)
if not runs:
    st.info("No runs yet - start one on **Run & preview**.")
    st.stop()

STAGES = ("fetched", "in_window", "prefiltered", "experience_ok", "new")
table = pd.DataFrame([{
    "Run": r.id, "Search": r.search_id, "Started (UTC)": r.started_at.strftime("%Y-%m-%d %H:%M"), "Mode": r.mode,
    "Status": r.status.replace("_", " "), "Matches": r.matches, "Sent": "✓" if r.sent else "",
    "Funnel": " → ".join(str(r.counts[k]) for k in STAGES if k in (r.counts or {})),
} for r in runs])
st.dataframe(table, hide_index=True, width="stretch")

failing = [b for b in board_health(ctx.engine, last_runs=10) if b.failures]
if failing:
    with st.expander(f"⚠️ {len(failing)} career site(s) failed in recent runs"):
        st.caption("A board that fails run after run has usually moved. Check it on the Companies page.")
        st.dataframe(pd.DataFrame([{"Company": b.company, "Board": b.source, "OK": f"{b.runs - b.failures}/{b.runs}",
                                    "Failing in a row": b.streak, "Last error": b.last_error[:160]} for b in failing]),
                     hide_index=True, width="stretch")

chosen = st.selectbox("Open a run", [r.id for r in runs], format_func=lambda i: f"Run {i}")
run = next(r for r in runs if r.id == chosen)
st.subheader(run.digest_subject or f"Run {run.id}")
if run.error:
    st.error(run.error)
if run.status == FAILED and run.thread_id:
    if st.button("Retry from where it stopped", help="Continues without fetching the boards again."):
        with st.spinner("Retrying..."):
            result = retry_run(ctx, run.id)
        (st.success if result.status != FAILED else st.error)(f"Run {run.id}: {result.status.replace('_', ' ')} {result.error}")
if run.counts:
    labels = {"fetched": "fetched", "in_window": "in the time window", "prefiltered": "matched role/place/type",
              "experience_ok": "fit your experience", "scored": "scored by the LLM", "new": "new matches"}
    st.caption(" → ".join(f"{run.counts[k]} {label}" for k, label in labels.items() if k in run.counts))
if run.digest_html:
    components.html(run.digest_html, height=700, scrolling=True)

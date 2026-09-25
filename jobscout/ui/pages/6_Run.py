"""Run & preview: run the search now, watch it work, then Send or Discard the digest."""

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from jobscout.notify.digest import format_age, safe_url
from jobscout.service import AWAITING_APPROVAL, FAILED, get_run, list_runs, load_run, resume_run, retry_run, run_search
from jobscout.ui.common import app, current_search, keyword_only_note

STEPS = {
    "load_profile": "Loaded your profile",
    "build_criteria": "Worked out the filters",
    "resolve_companies": "Matched companies to their job boards",
    "fetch_company": "Fetched a career site",
    "date_and_window": "Dated postings and kept the time window",
    "prefilter": "Checked role, place, type and keywords",
    "enrich_details": "Fetched full postings",
    "experience_filter": "Checked experience requirements",
    "judge_relevance": "Planned the relevance judging",
    "judge_batch": "Scored a batch of jobs",
    "rank": "Ranked the matches",
    "drop_already_sent": "Dropped jobs already emailed",
    "compose_digest": "Wrote the digest",
    "approve": "Ready",
    "send_email": "Sent the email",
}

st.title("Run & preview")
ctx = app()
search = current_search(ctx)
st.caption(f"Search **{search.name}**: {len(search.companies)} companies, last {search.window_hours:g}h"
           + (f", emailed to {search.email_to}" if search.email_to else " - no recipient set yet (Email & schedule)"))
keyword_only = keyword_only_note(ctx)
notice = st.session_state.pop("run_notice", None)
if notice:
    st.success(notice)

left, right = st.columns(2)
preview = left.button("▶ Run now and preview", type="primary", width="stretch")
dry = right.button("Dry run (never sends)", width="stretch")

if preview or dry:
    with st.status("Searching career sites...", expanded=True) as status:
        fetched = {"n": 0}

        def progress(node: str, values: dict) -> None:
            if node == "fetch_company":
                fetched["n"] += 1
                reports = values.get("source_reports", [])
                errors = [r for r in reports if not r.ok]
                name = reports[0].company if reports else "a company"
                status.update(label=f"Fetched {fetched['n']} career sites...")
                st.write(f"{'⚠️' if errors else '✓'} {name}: {sum(r.fetched for r in reports)} postings"
                         + (f" ({errors[0].error[:80]})" if errors else ""))
            elif node in STEPS:
                counts = values.get("counts") or {}
                st.write(f"✓ {STEPS[node]}" + (f" ({', '.join(f'{k} {v}' for k, v in counts.items())})" if counts else ""))

        result = run_search(ctx, search.id, mode="preview" if preview else "dry_run", on_update=progress)
        state = "error" if result.status == FAILED else "complete"
        status.update(label=f"Done: {result.digest.subject if result.digest else result.status}", state=state, expanded=False)
    st.session_state["run_id"] = result.run_id
    if result.status == FAILED:
        st.error(f"The run failed: {result.error}")
    st.session_state["last_result"] = result

result = st.session_state.get("last_result")
pending = [r for r in list_runs(ctx, search.id, limit=20) if r.status == AWAITING_APPROVAL and r.thread_id]
if result is None and pending:
    st.info(f"Run {pending[0].id} from {pending[0].started_at:%Y-%m-%d %H:%M} UTC is waiting for you to send or discard it.")
    result = load_run(ctx, pending[0].id)

if result is not None and result.digest is not None:
    matches = result.matches
    st.subheader(result.digest.subject)
    if matches:
        scored = any(sj.fit_score is not None for sj in matches)
        rows = [{
            "Company": sj.job.company, "Role": sj.job.title, "Link": safe_url(sj.job.url),
            "Location": sj.job.location_text or "—", "Posted": format_age(sj.job),
            "Experience": sj.job.experience.display() if sj.job.experience else "—",
            **({"Fit": sj.fit_score, "Why": sj.reason} if scored else {}),
        } for sj in matches]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
            column_config={"Link": st.column_config.LinkColumn("Link", display_text="open"),
                           "Fit": st.column_config.ProgressColumn("Fit", min_value=0, max_value=100, format="%d")})
    else:
        st.write("No new matches in this window.")
    counts = result.values.get("counts", {})
    funnel = [(label, counts[key]) for key, label in (("fetched", "Fetched"), ("in_window", "In window"),
              ("prefiltered", "Role/place/type"), ("experience_ok", "Experience"), ("new", "New matches")) if key in counts]
    if funnel:
        for column, (label, value) in zip(st.columns(len(funnel)), funnel, strict=True):
            column.metric(label, value)
    with st.expander("The email, as it will look"):
        components.html(result.digest.html, height=640, scrolling=True)
    for warning in result.values.get("warnings", []):
        st.warning(warning)

    row = get_run(ctx, result.run_id)
    if row.status == AWAITING_APPROVAL:
        left, right = st.columns(2)
        if left.button(f"✉ Send to {search.email_to or '(no recipient)'}", type="primary", width="stretch",
                       disabled=not search.email_to):
            with st.spinner("Sending..."):
                done = resume_run(ctx, row.id, "send")
            st.session_state["last_result"] = done
            if done.status == FAILED:
                st.error(f"Couldn't send: {done.error}. Fix the email settings, then retry from History.")
            else:
                st.session_state["run_notice"] = f"Sent to {search.email_to}. These jobs won't be emailed again."
                st.rerun()
        if right.button("Discard", width="stretch"):
            st.session_state["last_result"] = resume_run(ctx, row.id, "discard")
            st.toast("Discarded - nothing was sent or marked as seen.")
            st.rerun()
    elif row.status == FAILED:
        if st.button("Retry from where it stopped"):
            st.session_state["last_result"] = retry_run(ctx, row.id)
            st.rerun()
    else:
        st.caption(f"Run {row.id}: {row.status.replace('_', ' ')}.")

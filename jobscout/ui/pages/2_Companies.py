"""Companies: which career sites a search watches, plus adding and checking boards."""

import pandas as pd
import streamlit as st
import yaml

from jobscout.boards.check import check_sources
from jobscout.boards.companies.registry import CompanyRegistry
from jobscout.boards.discover import discover
from jobscout.boards.models import CompanySource
from jobscout.boards.probe_url import discover_from_url
from jobscout.boards.providers import REGISTRY as PROVIDERS
from jobscout.companies import save_company
from jobscout.searches import covered_companies
from jobscout.ui.common import UNDATED_PROVIDERS, app, current_search, registry, store_search

st.title("Companies")
st.caption("Pick the companies whose career sites this search watches. New searches start with every covered company.")

ctx = app()
reg = registry(ctx)
search = current_search(ctx)
selected = set(search.companies)


def coverage(entry) -> str:
    if not entry.resolved:
        return "✗ not covered"
    if all(s.provider in UNDATED_PROVIDERS for s in entry.sources):
        return "~ covered, no dates"
    return "✓ covered"


rows = [
    {"Watch": e.name in selected, "Company": e.name, "Coverage": coverage(e),
     "Board": ", ".join(s.describe() for s in e.sources) or "—", "Note": e.note}
    for e in sorted(reg.entries, key=lambda e: e.name.lower())
]
known = {r["Company"].lower() for r in rows}
rows += [{"Watch": True, "Company": name, "Coverage": "? not in the registry", "Board": "—", "Note": ""}
         for name in search.companies if name.lower() not in known and reg.lookup(name) is None]

counts = pd.Series([r["Coverage"][0] for r in rows]).value_counts()
st.markdown(f"**{len(selected)}** watched · {counts.get('✓', 0)} covered · {counts.get('~', 0)} covered without dates "
            f"· {counts.get('✗', 0)} not covered")
with st.expander("What the coverage marks mean"):
    st.markdown(
        "- **✓ covered**: JobScout reads this company's job board, with posting dates.\n"
        "- **~ covered, no dates**: the board lists jobs without dates, so a posting counts as new the day JobScout first sees it. "
        "The first run records the backlog without sending it.\n"
        "- **✗ not covered**: no readable job board (the note says why - usually a bot check). It's listed in your email so you know.\n"
    )

edited = st.data_editor(
    pd.DataFrame(rows),
    column_config={"Watch": st.column_config.CheckboxColumn("Watch", width="small")},
    disabled=["Company", "Coverage", "Board", "Note"],
    hide_index=True,
    width="stretch",
    height=420,
    key=f"companies-{search.id}",
)
chosen = edited.loc[edited["Watch"], "Company"].tolist()
left, middle, right = st.columns(3)
if left.button("Save selection", type="primary", width="stretch", disabled=set(chosen) == selected):
    store_search(ctx, search.model_copy(update={"companies": chosen}), f"Watching {len(chosen)} companies")
    st.rerun()
if middle.button("Select every covered company", width="stretch"):
    store_search(ctx, search.model_copy(update={"companies": covered_companies(reg)}))
    st.rerun()
if right.button("Clear all", width="stretch"):
    store_search(ctx, search.model_copy(update={"companies": []}))
    st.rerun()

st.divider()
st.subheader("Add a company")
with st.form("discover"):
    name = st.text_input("Company name", placeholder="e.g. Figma")
    careers_url = st.text_input("Careers page URL (optional)", placeholder="https://www.figma.com/careers/",
                                help="Lets JobScout spot which job-board vendor the page uses.")
    find = st.form_submit_button("Find its job board")
if find and name.strip():
    entry = reg.lookup(name.strip())
    if entry is not None and entry.resolved and not careers_url.strip():
        st.info(f"**{entry.name}** is already covered - tick it in the table above.")
    else:
        with st.spinner("Trying the common job-board vendors..."):
            if careers_url.strip():
                result = discover_from_url(name.strip(), careers_url.strip())
            else:
                [result] = discover([name.strip()], CompanyRegistry(entries=[]))
        st.session_state["discovered"] = result

result = st.session_state.get("discovered")
if result is not None:
    if result.found:
        st.success(f"Found **{result.company}** on `{result.source.provider}` - {result.total_jobs}+ open postings.")
        st.markdown("Sample titles (check it's the right company):\n" + "\n".join(f"- {t}" for t in result.sample_titles))
        if st.button(f"Add {result.company} and watch it", type="primary"):
            save_company(ctx.engine, result.company, [result.source], careers_url=result.careers_url)
            store_search(ctx, search.model_copy(update={"companies": list(dict.fromkeys([*search.companies, result.company]))}),
                         f"Added {result.company}")
            st.session_state.pop("discovered")
            st.rerun()
    else:
        st.warning(f"No job board found for **{result.company}** after {len(result.attempts)} tries. "
                   "If you know its board, add it by hand below.")

with st.expander("Add a board by hand (advanced)"):
    with st.form("manual"):
        manual_name = st.text_input("Company name")
        provider = st.selectbox("Job-board provider", sorted(PROVIDERS))
        config_text = st.text_area("Board config (YAML)", "board: acme",
                                   help="Greenhouse/Ashby: board. Lever: site. SmartRecruiters: company. "
                                        "Workday: host, tenant, site. See known_boards.yaml for examples.")
        if st.form_submit_button("Save company"):
            try:
                config = yaml.safe_load(config_text) or {}
                assert isinstance(config, dict), "the config must be a YAML mapping"
            except (yaml.YAMLError, AssertionError) as exc:
                st.error(f"Config isn't valid: {exc}")
            else:
                save_company(ctx.engine, manual_name.strip(), [CompanySource(provider, config)])
                store_search(ctx, search.model_copy(update={"companies": list(dict.fromkeys([*search.companies, manual_name.strip()]))}),
                             f"Added {manual_name.strip()}")
                st.rerun()

st.divider()
st.subheader("Check boards")
st.caption("Fetches a page from each watched board: it tells a board that's down or changed apart from one with no new jobs.")
if st.button("Check watched boards", disabled=not selected):
    with st.spinner(f"Checking {len(selected)} boards..."):
        results, unresolved = check_sources(sorted(selected), registry=reg)
    st.session_state["check"] = (results, unresolved)
check = st.session_state.get("check")
if check:
    results, unresolved = check
    ok = sum(r.ok for r in results)
    (st.success if ok == len(results) else st.warning)(f"{ok}/{len(results)} boards reachable.")
    st.dataframe(pd.DataFrame([
        {"Company": r.company, "Status": r.status, "Postings": r.total_jobs, "Dated": r.dated_jobs,
         "Time (ms)": r.elapsed_ms, "Error / sample": r.error or " · ".join(r.sample_titles)}
        for r in sorted(results, key=lambda r: (r.ok, r.company))
    ]), hide_index=True, width="stretch")
    if unresolved:
        st.caption("Not covered: " + ", ".join(unresolved))

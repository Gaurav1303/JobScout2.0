"""Filters: what counts as a match for this search."""

import streamlit as st

from jobscout.criteria import EMPLOYMENT_TYPES, SearchSettings, window_label
from jobscout.expand import expand_roles
from jobscout.profile import SENIORITY_LEVELS, load_profile
from jobscout.ui.common import app, current_search, keyword_only_note, store_search, tags

st.title("Filters")
ctx = app()
search = current_search(ctx)
settings = search.settings
stored = load_profile(ctx.engine)
profile = stored.profile if stored else None
st.caption(f"For the search **{search.name}**. Blank fields use your profile.")
keyword_only = keyword_only_note(ctx)

WINDOWS = {"12 hours": 12.0, "24 hours": 24.0, "48 hours": 48.0, "7 days": 168.0}
EMPLOYMENT_LABELS = {"full_time": "Full-time", "part_time": "Part-time", "contract": "Contract",
                     "internship": "Internship", "temporary": "Temporary"}

st.subheader("Roles")
roles = tags("Roles", settings.roles, key="roles",
             help="Job titles to look for. Leave empty to use your profile's target roles.")
if not roles and profile and profile.target_roles:
    st.caption("Using your profile's roles: " + ", ".join(profile.target_roles))

expander = ctx.settings.llm.for_role("role_expander")
if st.session_state.get("expanded_terms") is not None:
    st.session_state["terms"] = st.session_state.pop("expanded_terms")
terms = tags("Search terms", settings.search_terms, key="terms",
             help="Keywords sent to career sites that search by keyword (Workday, Amazon, Google, ...). "
                  "Empty: your roles, plus AI-suggested alternatives when a model is set up.")
if st.button("✨ Expand with AI", disabled=expander is None,
             help=None if expander else "Set up a language model in LLM settings first."):
    base = roles or (profile.target_roles if profile else [])
    if not base:
        st.warning("Add a role first.")
    else:
        try:
            with st.spinner("Asking the model for other titles employers use..."):
                st.session_state["expanded_terms"] = expand_roles(ctx.llm(), base, context=profile.headline if profile else "")
            st.rerun()
        except Exception as exc:  # noqa: BLE001 - show any provider error
            st.error(f"Couldn't expand: {exc}")

left, right = st.columns(2)
include = left.multiselect("Must mention one of", settings.include_keywords, default=settings.include_keywords,
                           accept_new_options=True, key="include", help="Title, team or description. Empty: no requirement.")
exclude = right.multiselect("Drop titles containing", settings.exclude_keywords, default=settings.exclude_keywords,
                            accept_new_options=True, key="exclude", help="e.g. Sales, Intern, Manager.")

st.subheader("Where")
locations = tags("Locations", settings.locations, key="locations",
                 help="Countries, cities or regions: India, Bangalore, Berlin, Europe, APAC. Empty: your profile's.")
if not locations and profile and profile.locations:
    st.caption("Using your profile's locations: " + ", ".join(profile.locations))
left, right = st.columns(2)
work_modes = left.multiselect("Work modes", ["remote", "hybrid", "onsite"], default=settings.work_modes, key="modes",
                              help="Empty accepts any, including postings that don't say.")
remote_anywhere = right.toggle("Also remote jobs based in other countries", settings.remote_anywhere, key="remote_anywhere",
                               help="e.g. 'Remote - US' for someone in India. Many of these only hire locally.")

st.subheader("Level")
left, middle, right = st.columns(3)
years = left.number_input("Your years of experience", min_value=0.0, max_value=60.0, value=settings.years_experience,
                          step=0.5, placeholder=f"Profile: {profile.years_experience:g}" if profile and profile.years_experience is not None else "Not set",
                          key="years", help="Jobs whose stated requirement you don't meet are dropped.")
unknown = middle.toggle("Keep jobs that state no requirement", settings.include_unknown_experience, key="unknown")
seniority = right.multiselect("Seniority", SENIORITY_LEVELS, default=settings.seniority, key="seniority",
                              help="From the title. Empty accepts any; titles without a level word are kept.")
left, right = st.columns(2)
employment = left.multiselect("Employment type", EMPLOYMENT_TYPES, default=settings.employment_types,
                              format_func=EMPLOYMENT_LABELS.get, key="employment", help="Empty accepts any.")
sde = right.selectbox("Software: SDE level on company ladders", [None, 1, 2, 3, 4, 5],
                      index=[None, 1, 2, 3, 4, 5].index(settings.sde_level), key="sde",
                      format_func=lambda v: "Off" if v is None else f"SDE-{v}",
                      help="A title at this level on its company's ladder passes even when its year range doesn't "
                           "(Salesforce MTS, Walmart SE III are SDE-2). Years stated in a posting always decide.")

st.subheader("Time window and results")
left, middle, right = st.columns(3)
labels = list(WINDOWS) + ["Custom"]
current = next((k for k, v in WINDOWS.items() if v == search.window_hours), "Custom")
window_choice = left.selectbox("Posted within", labels, index=labels.index(current), key="window")
window = WINDOWS.get(window_choice) or left.number_input("Hours", min_value=1.0, max_value=1440.0,
                                                          value=search.window_hours, step=1.0, key="window_hours")
min_fit = middle.slider("Minimum fit score", 0, 100, settings.min_fit_score, step=5, key="min_fit", disabled=keyword_only,
                        help="Jobs the judge scores below this are left out (and counted in the per-company summary).")
max_results = right.number_input("Max results per email", 1, 500, settings.max_results, key="max_results")
include_undated = st.toggle("Include postings with no date at all", settings.include_undated, key="undated",
                            help="Rarely needed: undated boards are dated by when JobScout first sees a posting.")

if st.button("Save filters", type="primary"):
    new_settings = SearchSettings(
        roles=roles, search_terms=terms, include_keywords=include, exclude_keywords=exclude, locations=locations,
        work_modes=work_modes, remote_anywhere=remote_anywhere, years_experience=years,
        include_unknown_experience=unknown, sde_level=sde, seniority=seniority, employment_types=employment,
        include_undated=include_undated, min_fit_score=min_fit, max_results=int(max_results),
    )
    store_search(ctx, search.model_copy(update={"settings": new_settings, "window_hours": float(window)}),
                 f"Filters saved (last {window_label(float(window))})")

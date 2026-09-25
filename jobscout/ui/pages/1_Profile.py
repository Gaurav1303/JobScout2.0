"""Profile: upload a resume, extract, review and edit."""

from pathlib import Path

import streamlit as st

from jobscout.profile import SENIORITY_LEVELS, Profile, ResumeError, ingest_resume, load_profile, save_profile
from jobscout.ui.common import app, privacy_note, tags

st.title("Your profile")
st.caption("Built from your resume. It fills in your searches' roles, locations and experience, "
           "and it's what the relevance judge compares every job against.")

ctx = app()
stored = load_profile(ctx.engine)
extractor = ctx.settings.llm.for_role("resume_extractor")

with st.container(border=True):
    st.subheader("Resume")
    upload = st.file_uploader("Upload your resume", type=["pdf", "docx", "txt", "md"],
                              help="PDF with selectable text, or DOCX. Scanned images can't be read.")
    if stored and stored.resume_path:
        st.caption(f"Current resume: `{Path(stored.resume_path).name}` · profile updated {stored.updated_at:%Y-%m-%d %H:%M} UTC")
    if extractor:
        st.caption(f"Extraction uses **{extractor.describe()}**.")
        privacy_note()
    else:
        st.caption("No language model set up: simple heuristics fill in what they can (name, skills, years). Review everything below.")

    left, right = st.columns(2)
    extract = left.button("Extract profile", type="primary", disabled=upload is None, width="stretch")
    again = right.button("Extract again from the current resume", disabled=not (stored and stored.resume_path), width="stretch")
    source: Path | None = None
    if extract and upload is not None:
        incoming = ctx.settings.resumes_dir / "incoming"
        incoming.mkdir(parents=True, exist_ok=True)
        source = incoming / Path(upload.name).name
        source.write_bytes(upload.getvalue())
    elif again and stored:
        source = Path(stored.resume_path)
    if source is not None:
        with st.spinner("Reading your resume..."):
            try:
                result = ingest_resume(source, engine=ctx.engine, resumes_dir=ctx.settings.resumes_dir,
                                       llm=ctx.llm(), force=again)
            except ResumeError as exc:
                st.error(str(exc))
                result = None
        if result is not None:
            if not result.extracted:
                st.info("That's the same resume as before, so your saved (and edited) profile was kept. "
                        "Use **Extract again** to redo it.")
            else:
                st.session_state["profile_notice"] = (result.method, result.warning)
                st.rerun()

notice = st.session_state.pop("profile_notice", None)
if notice:
    method, warning = notice
    st.success("Profile extracted " + ("by the language model." if method == "llm" else "with simple heuristics.")
               + " Check it below and save.")
    if warning:
        st.warning(warning)

profile = stored.profile if stored else Profile()
stamp = f"{stored.updated_at.timestamp():.0f}" if stored else "new"

with st.form("profile"):
    st.subheader("Review and edit")
    left, right = st.columns(2)
    name = left.text_input("Name", profile.name, key=f"name-{stamp}")
    headline = right.text_input("Headline", profile.headline, key=f"headline-{stamp}",
                                help="Your current role and focus, e.g. 'Backend engineer, payments'.")
    roles = tags("Target roles", profile.target_roles, key=f"roles-{stamp}",
                 help="Job titles you'd apply for next. Searches use these unless the Filters page sets its own.")
    left, middle, right = st.columns(3)
    years = left.number_input("Years of experience", min_value=0.0, max_value=60.0, value=profile.years_experience,
                              step=0.5, key=f"years-{stamp}", placeholder="Not set")
    seniority = middle.selectbox("Seniority", SENIORITY_LEVELS, key=f"seniority-{stamp}", placeholder="Not set",
                                 index=SENIORITY_LEVELS.index(profile.seniority) if profile.seniority else None)
    work_modes = right.multiselect("Work modes you want", ["remote", "hybrid", "onsite"], default=profile.work_modes,
                                   key=f"modes-{stamp}", help="Leave empty if any is fine.")
    skills = tags("Skills", profile.skills, key=f"skills-{stamp}")
    locations = tags("Locations", profile.locations, key=f"locations-{stamp}",
                     help="Countries, cities or regions: India, Berlin, Europe...")
    industries = tags("Industries", profile.industries, key=f"industries-{stamp}")
    summary = st.text_area("Summary", profile.summary, key=f"summary-{stamp}",
                           help="Two sentences on what you do best - the relevance judge reads this.")
    if st.form_submit_button("Save profile", type="primary"):
        saved = save_profile(ctx.engine, Profile(
            name=name, headline=headline, target_roles=roles, years_experience=years, seniority=seniority,
            skills=skills, locations=locations, work_modes=work_modes, industries=industries, summary=summary,
        ))
        st.toast("Profile saved")
        st.rerun()

if stored is None:
    st.info("No profile yet. Upload your resume above, or fill in the form and save.")

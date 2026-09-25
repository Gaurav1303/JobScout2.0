"""Streamlit entry point: `jobscout ui`, or `streamlit run jobscout/ui/app.py`."""

from pathlib import Path

import streamlit as st

from jobscout.settings import load_env

load_env()
st.set_page_config(page_title="JobScout", page_icon="🔭", layout="wide")

PAGES = Path(__file__).parent / "pages"
navigation = st.navigation(
    {
        "You": [
            st.Page(PAGES / "1_Profile.py", title="Profile", icon="🪪", default=True),
            st.Page(PAGES / "2_Companies.py", title="Companies", icon="🏢"),
            st.Page(PAGES / "3_Filters.py", title="Filters", icon="🎚️"),
        ],
        "Settings": [
            st.Page(PAGES / "4_LLM.py", title="LLM", icon="🧠"),
            st.Page(PAGES / "5_Email.py", title="Email & schedule", icon="✉️"),
        ],
        "Results": [
            st.Page(PAGES / "6_Run.py", title="Run & preview", icon="▶️"),
            st.Page(PAGES / "7_History.py", title="History", icon="🕘"),
        ],
    }
)
navigation.run()

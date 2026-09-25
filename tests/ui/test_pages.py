"""The Streamlit pages, driven headlessly with AppTest."""

from pathlib import Path

import pytest
import yaml
from streamlit.testing.v1 import AppTest

from jobscout.context import open_app
from jobscout.profile import load_profile
from jobscout.searches import get_search
from jobscout.service import list_runs
from jobscout.settings import AppSettings, load_settings

UI = Path(__file__).resolve().parents[2] / "jobscout" / "ui"
PAGES = sorted((UI / "pages").glob("*.py"))
GOLDEN = Path(__file__).resolve().parents[1] / "profile" / "golden"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("JOBSCOUT_CONFIG", raising=False)
    monkeypatch.delenv("JOBSCOUT_COMPANIES_FILE", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path / "home"


def page(name: str) -> AppTest:
    [path] = [p for p in PAGES if name in p.name]
    return AppTest.from_file(str(path), default_timeout=60).run()


def engine(home):
    return open_app(settings=AppSettings(data_dir=home)).engine


def button(at: AppTest, label: str):
    return next(b for b in at.button if b.label.startswith(label))


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.stem)
def test_every_page_renders_on_a_fresh_install(home, path):
    at = AppTest.from_file(str(path), default_timeout=60).run()
    assert not at.exception, at.exception


def test_entry_point_renders(home):
    at = AppTest.from_file(str(UI / "app.py"), default_timeout=60).run()
    assert not at.exception and at.title[0].value == "Your profile"


def test_profile_upload_extract_edit_save(home):
    at = page("Profile")
    at.file_uploader[0].upload("resume.txt", (GOLDEN / "financial_analyst.txt").read_bytes(), "text/plain").run()
    button(at, "Extract profile").click().run()
    assert not at.exception, at.exception
    assert "simple heuristics" in at.success[0].value
    stored = load_profile(engine(home))
    assert stored.profile.name == "Chen Wei"

    at.multiselect(key=next(m.key for m in at.multiselect if m.label == "Target roles")).set_value(["FP&A Analyst"])
    button(at, "Save profile").click().run()
    assert load_profile(engine(home)).profile.target_roles == ["FP&A Analyst"]


def test_filters_save(home):
    at = page("Filters")
    at.multiselect(key="roles").set_value(["Registered Nurse"])
    at.multiselect(key="locations").set_value(["Austin"])
    at.multiselect(key="modes").set_value(["onsite"])
    at.selectbox(key="window").select("48 hours")
    button(at, "Save filters").click().run()
    assert not at.exception, at.exception
    search = get_search(engine(home))
    assert search.settings.roles == ["Registered Nurse"] and search.settings.locations == ["Austin"]
    assert search.settings.work_modes == ["onsite"] and search.window_hours == 48


def test_llm_settings_save_to_config(home):
    at = page("LLM")
    assert at.toggle[0].value is False  # nothing configured yet: keyword-only
    at.toggle[0].set_value(True).run()
    at.selectbox[0].select("ollama").run()
    at.text_input[0].set_value("qwen3:8b")
    button(at, "Save LLM settings").click().run()
    assert not at.exception, at.exception
    saved = yaml.safe_load((home / "config.yaml").read_text())
    assert saved["llm"]["default"]["provider"] == "ollama" and saved["llm"]["default"]["model"] == "qwen3:8b"
    assert load_settings().llm.for_role("relevance_judge").base_url == "http://localhost:11434"


def test_email_and_schedule(home):
    at = page("Email")
    at.text_input[0].set_value("smtp.example.com")
    at.text_input[1].set_value("me@example.com")
    button(at, "Save email settings").click().run()
    assert load_settings().smtp.host == "smtp.example.com"

    at.text_input(key="test_to").set_value("me@example.com")
    at.selectbox[1].select("Weekdays").run()
    button(at, "Save digest settings").click().run()
    assert not at.exception, at.exception
    search = get_search(engine(home))
    assert search.email_to == "me@example.com" and search.schedule == "45 8 * * 1-5"


def test_companies_select_all_and_clear(home):
    at = page("Companies")
    button(at, "Clear all").click().run()
    assert get_search(engine(home)).companies == []
    button(at, "Select every covered company").click().run()
    assert "Stripe" in get_search(engine(home)).companies and "Walmart" not in get_search(engine(home)).companies


def test_run_preview_then_discard_then_history(home, fixture_board, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_COMPANIES_FILE", str(fixture_board[1]))
    from jobscout.searches import Search, save_search

    save_search(engine(home), Search(companies=["Demo Greenhouse Co"], settings={"roles": ["backend engineer"]},
                                     email_to="me@example.com"))
    at = page("Run")
    button(at, "▶ Run now and preview").click().run()
    assert not at.exception, at.exception
    assert "JobScout: 2 new matches" in at.subheader[0].value
    assert list_runs(open_app(settings=AppSettings(data_dir=home)))[0].status == "awaiting_approval"
    button(at, "Discard").click().run()
    assert list_runs(open_app(settings=AppSettings(data_dir=home)))[0].status == "discarded"

    history = page("History")
    assert not history.exception and history.selectbox[0].value == 1
    assert "discarded" in history.dataframe[0].value["Status"].tolist()


def test_run_page_restores_a_waiting_preview(home, fixture_board, monkeypatch):
    import httpx

    from jobscout.searches import Search, save_search
    from jobscout.service import run_search

    monkeypatch.setenv("JOBSCOUT_COMPANIES_FILE", str(fixture_board[1]))
    ctx = open_app(settings=AppSettings(data_dir=home))
    save_search(ctx.engine, Search(companies=["Demo Lever Co"], settings={"roles": ["backend engineer"]}, email_to="me@example.com"))
    run_search(ctx, mode="preview", http=httpx.Client(transport=httpx.HTTPTransport()))

    at = page("Run")  # a fresh session, e.g. after a reload
    assert not at.exception, at.exception
    assert "is waiting for you to send or discard it" in at.info[-1].value
    button(at, "Discard").click().run()
    assert list_runs(ctx)[0].status == "discarded"

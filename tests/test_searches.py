from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

from jobscout.context import open_app
from jobscout.maintenance import prune
from jobscout.searches import Search, get_search, list_searches, save_search, search_from_yaml
from jobscout.settings import AppSettings

FAANGSCOUT_SCOUT_YAML = """
role: software engineer
hours: 24
location: India
experience: 3
companies:
  - Stripe
  - Amazon
  - Microsoft
  - Amazon
"""


def test_imports_faangscout_1_scout_yaml():
    search = search_from_yaml(yaml.safe_load(FAANGSCOUT_SCOUT_YAML))
    assert search.companies == ["Stripe", "Amazon", "Microsoft"]
    s = search.settings
    assert (s.roles, s.locations, s.years_experience, s.sde_level) == (["software engineer"], ["India"], 3, 2)
    assert search.window_hours == 24


def test_experience_dict_and_comma_companies():
    search = search_from_yaml({"companies": "Stripe, Adobe", "experience": {"years": 5, "sde": 3}, "hours": 48})
    assert search.companies == ["Stripe", "Adobe"]
    assert (search.settings.years_experience, search.settings.sde_level, search.window_hours) == (5, 3, 48)


def test_round_trips_its_own_export(tmp_path):
    original = Search(id="x", name="Remote EU design", companies=["Figma"], schedule="45 8 * * 1-5", email_to="me@example.com",
                      settings={"roles": ["Product Designer"], "work_modes": ["remote"], "locations": ["Europe"]})
    dumped = yaml.safe_dump(original.model_dump(mode="json"))
    assert search_from_yaml(yaml.safe_load(dumped), search_id="ignored") == original


def test_saved_searches(tmp_path):
    app = open_app(settings=AppSettings(data_dir=tmp_path))
    save_search(app.engine, Search(id="b", name="B"))
    save_search(app.engine, Search(id="a", name="A", active=False))
    assert [s.id for s in list_searches(app.engine)] == ["b", "a"]
    assert [s.id for s in list_searches(app.engine, active_only=True)] == ["b"]
    assert get_search(app.engine, "a").name == "A" and get_search(app.engine, "zzz") is None


def test_the_real_faangscout_config_imports():
    path = Path("/home/user/FaangScout/scout.yaml")
    if not path.exists():
        return
    search = search_from_yaml(yaml.safe_load(path.read_text()))
    assert len(search.companies) > 50 and search.settings.locations == ["India"]


def test_maintenance_drops_old_checkpoints(tmp_path, monkeypatch, fixture_board):
    import httpx

    from jobscout.service import run_search

    monkeypatch.setenv("JOBSCOUT_COMPANIES_FILE", str(fixture_board[1]))
    app = open_app(settings=AppSettings(data_dir=tmp_path))
    save_search(app.engine, Search(companies=["Demo Lever Co"], settings={"roles": ["engineer"]}))
    result = run_search(app, mode="dry_run", http=httpx.Client(transport=httpx.HTTPTransport()))
    assert prune(app)["checkpoint_threads"] == 0
    assert prune(app, now=datetime.now(UTC) + timedelta(days=15))["checkpoint_threads"] == 1
    from jobscout.service import get_run

    assert get_run(app, result.run_id).thread_id == ""

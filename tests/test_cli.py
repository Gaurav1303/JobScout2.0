import json

from typer.testing import CliRunner

from jobscout.cli import app

runner = CliRunner()


def test_check_reports_every_fixture_board(fixture_board):
    _, overrides = fixture_board
    result = runner.invoke(app, ["check", "--companies-file", str(overrides), "Demo Greenhouse Co", "Demo Amazon",
                                 "--role", "backend engineer"])
    assert result.exit_code == 0, result.output
    assert "[OK] Demo Greenhouse Co (greenhouse:demo)" in result.output
    assert "[OK] Demo Amazon (amazon)" in result.output
    assert "2/2 board(s) reachable." in result.output


def test_check_fails_for_uncovered_company_and_names_why(fixture_board):
    _, overrides = fixture_board
    result = runner.invoke(app, ["check", "--companies-file", str(overrides), "Walmart", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.output)["unresolved"] == ["Walmart"]

    text = runner.invoke(app, ["check", "--companies-file", str(overrides), "Walmart"])
    assert "[UNRESOLVED] Walmart - no board configured (search runs through a versioned GraphQL" in text.output


def test_profile_ingest_show_and_edit(tmp_path, monkeypatch):
    from tests.profile.conftest import load_golden

    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    resume = load_golden("product_designer").write(tmp_path)

    result = runner.invoke(app, ["profile", "ingest", str(resume)])
    assert result.exit_code == 0, result.output
    assert "Extracted with simple heuristics" in result.output
    assert "Daniel Okafor" in result.output

    again = runner.invoke(app, ["profile", "ingest", str(resume)])
    assert "unchanged; kept your saved profile" in again.output

    monkeypatch.setattr("click.edit", lambda text, extension: text.replace("target_roles:", "target_roles:\n- UX Lead\n#"))
    assert runner.invoke(app, ["profile", "edit"]).exit_code == 0
    shown = json.loads(runner.invoke(app, ["profile", "show", "--json"]).output)
    assert shown["target_roles"][0] == "UX Lead"


def test_profile_show_without_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["profile", "show"])
    assert result.exit_code == 1 and "No profile yet" in result.output


def _demo_search(tmp_path, monkeypatch, overrides):
    import yaml

    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("JOBSCOUT_COMPANIES_FILE", str(overrides))
    monkeypatch.chdir(tmp_path)

    def edit(text, extension):
        data = yaml.safe_load(text)
        data["companies"] = ["Demo Greenhouse Co", "Walmart"]
        data["settings"]["roles"] = ["backend engineer"]
        data["email_to"] = "me@example.com"
        return yaml.safe_dump(data)

    monkeypatch.setattr("click.edit", edit)
    assert runner.invoke(app, ["search", "edit"]).exit_code == 0


def test_run_dry_run_prints_the_digest(fixture_board, tmp_path, monkeypatch):
    _demo_search(tmp_path, monkeypatch, fixture_board[1])
    result = runner.invoke(app, ["run", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "2 new matches - My job search" in result.output
    assert "- Walmart: not covered" in result.output
    assert "Run 1: dry run - JobScout: 2 new matches" in result.output


def test_preview_can_be_declined(fixture_board, tmp_path, monkeypatch):
    _demo_search(tmp_path, monkeypatch, fixture_board[1])
    result = runner.invoke(app, ["preview"], input="n\n")
    assert result.exit_code == 0, result.output
    assert "Send this email to me@example.com?" in result.output
    assert "Run 1: discarded" in result.output


def test_send_without_smtp_fails_with_a_retry_hint(fixture_board, tmp_path, monkeypatch):
    _demo_search(tmp_path, monkeypatch, fixture_board[1])
    result = runner.invoke(app, ["run"])
    assert result.exit_code == 1
    assert "email isn't set up" in result.output and "jobscout retry 1" in result.output


def test_discover_skips_companies_that_already_have_a_board(tmp_path):
    out = tmp_path / "found.yaml"
    result = runner.invoke(app, ["discover", "Stripe", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert "nothing to discover" in result.output
    assert out.read_text().strip().endswith("companies: []")


def test_search_import_export_and_schedule_list(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "scout.yaml").write_text("role: software engineer\nhours: 48\nlocation: India\ncompanies: [Stripe, Adobe]\n")
    result = runner.invoke(app, ["search", "import", "scout.yaml"])
    assert result.exit_code == 0 and "Imported 2 companies" in result.output

    assert runner.invoke(app, ["schedule", "--list"]).output.startswith("No active search has a schedule")

    exported = tmp_path / "out.yaml"
    assert runner.invoke(app, ["search", "export", str(exported)]).exit_code == 0
    import yaml

    data = yaml.safe_load(exported.read_text())
    assert data["window_hours"] == 48 and data["settings"]["roles"] == ["software engineer"]
    data["schedule"] = "45 8 * * 1-5"
    exported.write_text(yaml.safe_dump(data))
    assert runner.invoke(app, ["search", "import", str(exported)]).exit_code == 0
    listed = runner.invoke(app, ["schedule", "--list"])
    assert "default: weekdays at 08:45 - next" in listed.output


def test_email_test_reports_missing_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["email", "test", "--to", "me@example.com"])
    assert result.exit_code == 1 and "isn't set up" in result.output

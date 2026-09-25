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


def test_discover_skips_companies_that_already_have_a_board(tmp_path):
    out = tmp_path / "found.yaml"
    result = runner.invoke(app, ["discover", "Stripe", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert "nothing to discover" in result.output
    assert out.read_text().strip().endswith("companies: []")

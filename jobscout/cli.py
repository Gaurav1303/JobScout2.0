"""Command line: ``jobscout check``, ``jobscout discover``, ..."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from .boards.check import check_sources
from .boards.companies.registry import load_registry
from .boards.discover import discover as discover_boards
from .boards.discover import to_registry_yaml

app = typer.Typer(help="JobScout: watch career sites for new openings that match your resume.", no_args_is_help=True)

CompaniesArg = Annotated[
    list[str] | None,
    typer.Argument(help="Company names. Default: every company in the registry with a board."),
]
CompaniesFile = Annotated[
    Path | None,
    typer.Option("--companies-file", help="YAML registry overrides merged over the bundled registry."),
]
JsonFlag = Annotated[bool, typer.Option("--json", help="Machine-readable output.")]


@app.command()
def check(
    companies: CompaniesArg = None,
    role: Annotated[str | None, typer.Option(help="Search term for boards that search by keyword.")] = None,
    companies_file: CompaniesFile = None,
    as_json: JsonFlag = False,
) -> None:
    """Check that each company's career site answers and parses. Exits 1 if any fail."""
    registry = load_registry(companies_file)
    names = companies or [e.name for e in registry.entries if e.resolved]
    results, unresolved = check_sources(names, registry=registry, role=role)
    failed = [r for r in results if not r.ok]

    if as_json:
        typer.echo(json.dumps({
            "results": [
                {"company": r.company, "source": r.source, "status": r.status, "ok": r.ok,
                 "total_jobs": r.total_jobs, "dated_jobs": r.dated_jobs, "sample_titles": r.sample_titles,
                 "error": r.error, "elapsed_ms": r.elapsed_ms}
                for r in results
            ],
            "unresolved": unresolved,
        }, indent=2))
        raise typer.Exit(1 if failed or unresolved else 0)

    if not results and not unresolved:
        typer.echo("Nothing to check.")
        raise typer.Exit(1)
    for r in sorted(results, key=lambda r: r.company.lower()):
        typer.echo(f"[{r.status}] {r.company} ({r.source}) - {r.elapsed_ms}ms")
        if r.error:
            typer.echo(f"    error: {r.error}")
        else:
            typer.echo(f"    {r.total_jobs} posting(s) returned, {r.dated_jobs} with a usable date")
            for title in r.sample_titles:
                typer.echo(f"      - {title}")
    for name in unresolved:
        entry = registry.lookup(name)
        note = f" ({entry.note})" if entry and entry.note else ""
        typer.echo(f"[UNRESOLVED] {name} - no board configured{note}")
    typer.echo(f"\n{len(results) - len(failed)}/{len(results)} board(s) reachable.")
    from .health import by_provider

    summary = by_provider((r.source, r.ok) for r in results)
    if len(summary) > 1:
        typer.echo("By provider: " + ", ".join(f"{p} {ok}/{total}" for p, ok, total in summary))
    raise typer.Exit(1 if failed or unresolved else 0)


@app.command()
def discover(
    companies: Annotated[list[str], typer.Argument(help="Companies to find a job board for.")],
    out: Annotated[Path, typer.Option(help="Where to write the boards found, as a registry overrides file.")] = Path(
        "discovered.yaml"
    ),
    careers_url: Annotated[str | None, typer.Option(help="The company's careers page: find the board it links to.")] = None,
    companies_file: CompaniesFile = None,
    as_json: JsonFlag = False,
) -> None:
    """Probe common job-board vendors for companies with no configured board."""
    registry = load_registry(companies_file)
    if careers_url:
        from .boards.probe_url import discover_from_url

        if len(companies) != 1:
            typer.echo("--careers-url takes exactly one company name.", err=True)
            raise typer.Exit(2)
        results = [discover_from_url(companies[0], careers_url)]
    else:
        results = discover_boards(companies, registry)
    out.write_text(to_registry_yaml(results))

    if as_json:
        typer.echo(json.dumps([
            {"company": r.company, "found": r.found,
             "provider": r.source.provider if r.source else None,
             "config": r.source.config if r.source else None,
             "total_jobs": r.total_jobs, "sample_titles": r.sample_titles,
             "attempts": [{"provider": a.provider, "config": a.config, "outcome": a.outcome, "detail": a.detail}
                          for a in r.attempts]}
            for r in results
        ], indent=2))
        return

    if not results:
        typer.echo("Every company already has a configured board - nothing to discover.")
    for r in results:
        if r.found:
            typer.echo(f"[FOUND] {r.company} -> {r.source.provider} {r.source.config} "
                       f"({r.total_jobs}+ postings, {len(r.attempts)} probe(s), {r.elapsed_ms}ms)")
            for title in r.sample_titles:
                typer.echo(f"      - {title}")
        else:
            typer.echo(f"[NOT FOUND] {r.company} ({len(r.attempts)} probe(s), {r.elapsed_ms}ms)")
            for a in r.attempts[-2:]:
                typer.echo(f"      last tried {a.provider} {a.config}: {a.outcome} {a.detail}")
    typer.echo(f"\n{sum(r.found for r in results)}/{len(results)} discovered; wrote {out}")


llm_app = typer.Typer(help="Language model settings.", no_args_is_help=True)
app.add_typer(llm_app, name="llm")

ConfigOpt = Annotated[Path | None, typer.Option("--config", help="config.yaml to use (default: see README).")]


@llm_app.command("check")
def llm_check(
    role: Annotated[list[str] | None, typer.Option(help="Only these roles (default: all).")] = None,
    config: ConfigOpt = None,
) -> None:
    """Send a tiny prompt to each role's model and report whether it answered."""
    from .llm import ROLES, check_connection
    from .settings import load_settings

    settings = load_settings(config)
    failed = False
    checked: dict[str, tuple[bool, str]] = {}
    for name in role or ROLES:
        model = settings.llm.for_role(name)
        if model is None:
            typer.echo(f"[KEYWORD-ONLY] {name}: no model configured")
            continue
        key = model.model_dump_json()
        if key not in checked:
            checked[key] = check_connection(model)
        ok, detail = checked[key]
        failed |= not ok
        typer.echo(f"[{'OK' if ok else 'FAILED'}] {name}: {detail}")
    raise typer.Exit(1 if failed else 0)


@llm_app.command("eval")
def llm_eval(
    model: Annotated[str | None, typer.Option(help="Try another model: provider:model, e.g. ollama:qwen3:8b.")] = None,
    threshold: Annotated[int, typer.Option(help="Fit score that counts as a match.")] = 60,
    config: ConfigOpt = None,
) -> None:
    """Score the labelled eval set (50 postings, 3 professions) with the relevance judge."""
    from .evals import run_judge_eval
    from .llm import LLM, LLMUnavailable
    from .settings import load_settings

    settings = load_settings(config).llm
    if model:
        provider, _, name = model.partition(":")
        settings = settings.model_copy(update={"roles": {**settings.roles, "relevance_judge": {"provider": provider, "model": name}}})
        settings = type(settings).model_validate(settings.model_dump())
    settings = settings.model_copy(update={"cache": False, "budget": settings.budget.model_copy(update={"max_calls_per_run": 50})})
    try:
        report = run_judge_eval(LLM(settings), threshold=threshold)
    except LLMUnavailable as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    for case in report.cases:
        mark = "ok  " if case.predicted(threshold) is case.expected else "MISS"
        score = "--" if case.fit_score is None else f"{case.fit_score:>3}"
        typer.echo(f"{mark} {score}  {'fit' if case.expected else 'no '}  {case.profile:<8} {case.title} ({case.location})")
    typer.echo("\n" + report.summary())


profile_app = typer.Typer(help="Your profile, built from your resume.", no_args_is_help=True)
app.add_typer(profile_app, name="profile")


@profile_app.command("ingest")
def profile_ingest(
    resume: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="PDF, DOCX, TXT or MD resume.")],
    force: Annotated[bool, typer.Option(help="Extract again even if the resume hasn't changed.")] = False,
    config: ConfigOpt = None,
) -> None:
    """Read a resume and build your profile from it (by the LLM, or heuristics without one)."""
    from .context import open_app
    from .profile import ResumeError, ingest_resume

    ctx = open_app(config)
    try:
        result = ingest_resume(resume, engine=ctx.engine, resumes_dir=ctx.settings.resumes_dir, llm=ctx.llm(), force=force)
    except ResumeError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    if not result.extracted:
        typer.echo("This resume is unchanged; kept your saved profile (use --force to extract again).")
    else:
        how = "the LLM" if result.method == "llm" else "simple heuristics (no LLM configured)"
        typer.echo(f"Extracted with {how}.")
        if result.warning:
            typer.echo(f"Warning: {result.warning}")
    _print_profile(result.stored.profile)
    typer.echo("\nReview it with `jobscout profile edit`.")


@profile_app.command("show")
def profile_show(config: ConfigOpt = None, as_json: JsonFlag = False) -> None:
    """Print your saved profile."""
    from .context import open_app
    from .profile import load_profile

    stored = load_profile(open_app(config).engine)
    if stored is None:
        typer.echo("No profile yet - run `jobscout profile ingest resume.pdf`.")
        raise typer.Exit(1)
    if as_json:
        typer.echo(stored.profile.model_dump_json(indent=2))
    else:
        _print_profile(stored.profile)


@profile_app.command("edit")
def profile_edit(config: ConfigOpt = None) -> None:
    """Edit your profile as YAML in $EDITOR."""
    import click
    import yaml
    from pydantic import ValidationError

    from .context import open_app
    from .profile import Profile, load_profile, save_profile

    ctx = open_app(config)
    stored = load_profile(ctx.engine)
    current = stored.profile if stored else Profile()
    edited = click.edit(yaml.safe_dump(current.model_dump(mode="json"), sort_keys=False, allow_unicode=True),
                        extension=".yaml")
    if edited is None:
        typer.echo("No changes.")
        return
    try:
        profile = Profile.model_validate(yaml.safe_load(edited) or {})
    except (ValidationError, yaml.YAMLError) as exc:
        typer.echo(f"Not saved: {exc}", err=True)
        raise typer.Exit(1) from exc
    save_profile(ctx.engine, profile)
    typer.echo("Saved.")


SearchOpt = Annotated[str, typer.Option("--search", help="Saved search id.")]


@app.command()
def run(
    search: SearchOpt = "default",
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Search and print the digest; send and record nothing.")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show each step as it finishes.")] = False,
    config: ConfigOpt = None,
) -> None:
    """Run a search now and email the digest (or just print it with --dry-run)."""
    from .context import open_app
    from .service import run_search

    ctx = open_app(config)
    result = run_search(ctx, search, mode="dry_run" if dry_run else "send", on_update=_progress(verbose))
    if not dry_run:
        from .maintenance import prune

        prune(ctx)  # the scheduler does this nightly; `run` from an OS cron needs it too
    _report_run(result, print_digest=dry_run)


@app.command()
def preview(
    search: SearchOpt = "default",
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Send without asking.")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show each step as it finishes.")] = False,
    config: ConfigOpt = None,
) -> None:
    """Run a search, show the digest, then send it only if you say so."""
    from .context import open_app
    from .service import AWAITING_APPROVAL, resume_run, run_search

    ctx = open_app(config)
    result = run_search(ctx, search, mode="preview", on_update=_progress(verbose))
    if result.status != AWAITING_APPROVAL:
        _report_run(result, print_digest=True)
        return
    typer.echo(result.digest.text)
    send = yes or typer.confirm(f"Send this email to {result.values['search'].email_to or '(no recipient set)'}?", default=False)
    _report_run(resume_run(ctx, result.run_id, "send" if send else "discard"), print_digest=False)


def _progress(verbose: bool):
    if not verbose:
        return None

    def show(node: str, values: dict) -> None:
        counts = ", ".join(f"{k}={v}" for k, v in (values.get("counts") or {}).items())
        typer.echo(f"  ✓ {node}{f' ({counts})' if counts else ''}", err=True)

    return show


def _report_run(result, *, print_digest: bool) -> None:
    from .service import FAILED

    if print_digest and result.digest is not None:
        typer.echo(result.digest.text)
    counts = result.values.get("counts", {})
    funnel = " → ".join(f"{k} {v}" for k, v in counts.items() if k in ("fetched", "in_window", "prefiltered", "experience_ok", "new"))
    typer.echo(f"Run {result.run_id}: {result.status.replace('_', ' ')}"
               + (f" - {result.digest.subject}" if result.digest else "") + (f"\n  {funnel}" if funnel else ""))
    if result.status == FAILED:
        typer.echo(f"Error: {result.error}\nFix it, then `jobscout retry {result.run_id}` continues from where it stopped.", err=True)
        raise typer.Exit(1)


@app.command()
def retry(run_id: Annotated[int, typer.Argument(help="The failed run's number.")], config: ConfigOpt = None) -> None:
    """Continue a failed run from its last completed step (the boards aren't fetched again)."""
    from .context import open_app
    from .service import retry_run

    _report_run(retry_run(open_app(config), run_id), print_digest=False)


search_app = typer.Typer(help="Saved searches: filters, companies, schedule, recipient.", no_args_is_help=True)
app.add_typer(search_app, name="search")


@search_app.command("show")
def search_show(search: SearchOpt = "default", config: ConfigOpt = None) -> None:
    """Print a saved search as YAML."""
    import yaml

    from .companies import app_registry
    from .context import open_app
    from .searches import DEFAULT_SEARCH_ID, ensure_default_search, get_search

    ctx = open_app(config)
    found = get_search(ctx.engine, search)
    if found is None and search == DEFAULT_SEARCH_ID:
        found = ensure_default_search(ctx.engine, app_registry(ctx.engine))
    if found is None:
        typer.echo(f"No saved search {search!r}.", err=True)
        raise typer.Exit(1)
    typer.echo(yaml.safe_dump(found.model_dump(mode="json"), sort_keys=False, allow_unicode=True))


@search_app.command("edit")
def search_edit(search: SearchOpt = "default", config: ConfigOpt = None) -> None:
    """Edit a saved search as YAML in $EDITOR."""
    import click
    import yaml
    from pydantic import ValidationError

    from .companies import app_registry
    from .context import open_app
    from .searches import Search, ensure_default_search, get_search, new_search, save_search

    ctx = open_app(config)
    current = get_search(ctx.engine, search) or (
        ensure_default_search(ctx.engine, app_registry(ctx.engine)) if search == "default"
        else new_search(app_registry(ctx.engine), id=search, name=search)
    )
    edited = click.edit(yaml.safe_dump(current.model_dump(mode="json"), sort_keys=False, allow_unicode=True), extension=".yaml")
    if edited is None:
        typer.echo("No changes.")
        return
    try:
        updated = Search.model_validate({**(yaml.safe_load(edited) or {}), "id": current.id})
    except (ValidationError, yaml.YAMLError) as exc:
        typer.echo(f"Not saved: {exc}", err=True)
        raise typer.Exit(1) from exc
    save_search(ctx.engine, updated)
    typer.echo("Saved.")


@search_app.command("import")
def search_import(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="A search YAML, or FaangScout 1.0's scout.yaml.")],
    search: SearchOpt = "default",
    config: ConfigOpt = None,
) -> None:
    """Replace a saved search with one from a YAML file (keeps its schedule and recipient if the file has none)."""
    import yaml

    from .context import open_app
    from .searches import get_search, save_search, search_from_yaml

    ctx = open_app(config)
    imported = search_from_yaml(yaml.safe_load(path.read_text()) or {}, search_id=search)
    existing = get_search(ctx.engine, search)
    if existing is not None:
        keep = {k: getattr(existing, k) for k in ("schedule", "email_to") if not getattr(imported, k)}
        imported = imported.model_copy(update=keep)
    save_search(ctx.engine, imported)
    typer.echo(f"Imported {len(imported.companies)} companies into search {imported.id!r}.")


@search_app.command("export")
def search_export(
    path: Annotated[Path, typer.Argument(dir_okay=False, help="Where to write the YAML.")],
    search: SearchOpt = "default",
    config: ConfigOpt = None,
) -> None:
    """Write a saved search to a YAML file."""
    import yaml

    from .context import open_app
    from .searches import get_search

    found = get_search(open_app(config).engine, search)
    if found is None:
        typer.echo(f"No saved search {search!r}.", err=True)
        raise typer.Exit(1)
    path.write_text(yaml.safe_dump(found.model_dump(mode="json"), sort_keys=False, allow_unicode=True))
    typer.echo(f"Wrote {path}.")


@app.command()
def schedule(
    list_only: Annotated[bool, typer.Option("--list", help="Show when each search runs next, then exit.")] = False,
    config: ConfigOpt = None,
) -> None:
    """Run scheduled searches in the foreground (keep this running, or use an OS cron with `jobscout run`)."""
    import logging

    from .context import open_app
    from .scheduler import ScoutScheduler, describe
    from .searches import list_searches

    ctx = open_app(config)
    scheduler = ScoutScheduler(ctx)
    schedules = {s.id: s.schedule for s in list_searches(ctx.engine, active_only=True)}
    upcoming = scheduler.upcoming()
    if not upcoming:
        typer.echo("No active search has a schedule - set one in the app (Email & schedule) or `jobscout search edit`.")
        if list_only:
            return
    for search_id, when in upcoming:
        next_run = when.strftime("%a %Y-%m-%d %H:%M %Z") if when else "invalid schedule"
        typer.echo(f"{search_id}: {describe(schedules[search_id])} - next {next_run}")
    if list_only:
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    typer.echo("Scheduler running; Ctrl+C to stop.")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        typer.echo("Stopped.")


@app.command()
def ui(
    port: Annotated[int, typer.Option(help="Port for the web UI.")] = 8501,
    headless: Annotated[bool, typer.Option(help="Don't open a browser (for servers).")] = False,
    config: ConfigOpt = None,
) -> None:
    """Open the web UI (Streamlit) in your browser."""
    import os
    import subprocess
    import sys

    from .settings import CONFIG_ENV

    env = dict(os.environ)
    if config:
        env[CONFIG_ENV] = str(config.resolve())
    app_path = Path(__file__).parent / "ui" / "app.py"
    command = [sys.executable, "-m", "streamlit", "run", str(app_path), "--server.port", str(port),
               "--browser.gatherUsageStats", "false", "--client.toolbarMode", "minimal",
               "--server.headless", "true" if headless else "false"]
    raise typer.Exit(subprocess.call(command, env=env))


@app.command()
def health(
    runs: Annotated[int, typer.Option(help="How many recent runs to look at.")] = 10,
    config: ConfigOpt = None,
) -> None:
    """Which career sites have been failing across recent runs."""
    from .context import open_app
    from .health import board_health, by_provider

    boards = board_health(open_app(config).engine, last_runs=runs)
    if not boards:
        typer.echo("No runs recorded yet.")
        return
    failing = [b for b in boards if b.failures]
    if not failing:
        typer.echo(f"All {len(boards)} boards answered in every one of the last {runs} runs.")
    for b in failing:
        streak = f", failing {b.streak} runs in a row" if b.streak > 1 else ""
        typer.echo(f"[{b.runs - b.failures}/{b.runs} ok{streak}] {b.company} ({b.source}): {b.last_error[:140]}")
    rates = by_provider((b.source, b.failures == 0) for b in boards)
    typer.echo("\nBoards with no failures, by provider: " + ", ".join(f"{p} {ok}/{total}" for p, ok, total in rates))


email_app = typer.Typer(help="Email settings.", no_args_is_help=True)
app.add_typer(email_app, name="email")


@email_app.command("test")
def email_test(
    to: Annotated[str, typer.Option(help="Recipient address.")],
    config: ConfigOpt = None,
) -> None:
    """Send a test email with the SMTP settings in config.yaml."""
    from .notify.email import EmailError, send_test_email
    from .settings import load_settings

    try:
        send_test_email(load_settings(config).smtp, to)
    except EmailError as exc:
        typer.echo(f"Failed: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Sent a test email to {to}.")


def _print_profile(profile) -> None:
    rows = [
        ("Name", profile.name),
        ("Headline", profile.headline),
        ("Target roles", ", ".join(profile.target_roles)),
        ("Experience", f"{profile.years_experience:g} years" if profile.years_experience is not None else ""),
        ("Seniority", profile.seniority or ""),
        ("Skills", ", ".join(profile.skills)),
        ("Locations", ", ".join(profile.locations)),
        ("Work modes", ", ".join(profile.work_modes)),
        ("Industries", ", ".join(profile.industries)),
        ("Summary", profile.summary),
    ]
    for label, value in rows:
        typer.echo(f"{label + ':':14} {value or '-'}")


if __name__ == "__main__":
    app()

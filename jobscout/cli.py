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
    raise typer.Exit(1 if failed or unresolved else 0)


@app.command()
def discover(
    companies: Annotated[list[str], typer.Argument(help="Companies to find a job board for.")],
    out: Annotated[Path, typer.Option(help="Where to write the boards found, as a registry overrides file.")] = Path(
        "discovered.yaml"
    ),
    companies_file: CompaniesFile = None,
    as_json: JsonFlag = False,
) -> None:
    """Probe common job-board vendors for companies with no configured board."""
    registry = load_registry(companies_file)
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

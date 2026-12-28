"""Unjiggle CLI entry point."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json as _json
import os
import sys
from datetime import datetime
from pathlib import Path

import click
from rich.console import Console
from rich.progress import Progress
from rich.table import Table

from unjiggle import __version__
from unjiggle.llm import LLMError, provider_api_errors

console = Console()
UNJIGGLE_DIR = Path.home() / ".unjiggle"
BACKUP_DIR = UNJIGGLE_DIR / "backups"


WEBSITE_URL = "https://unjiggle.com"
GITHUB_URL = "https://github.com/chungty/unjiggle"


@click.group(invoke_without_command=True)
@click.version_option(version=__version__)
@click.pass_context
def main(ctx):
    """Unjiggle: AI-powered iPhone home screen organizer."""
    if ctx.invoked_subcommand is None:
        # First-run experience: guide the user
        console.print("\n[bold]Unjiggle[/bold] v" + __version__ + "\n")
        console.print("  Connect your iPhone via USB, then:\n")
        console.print("  [bold]unjiggle go[/bold]              Full experience: scan → score → AI analysis → share card")
        console.print("  [bold]unjiggle safety-test[/bold]     Check reads and save a verified backup (no device write)")
        console.print("  [bold]unjiggle scan[/bold]            See your home screen layout")
        console.print("  [bold]unjiggle score[/bold]           Get your organization score")
        console.print("  [bold]unjiggle analyze[/bold]         AI-powered observations")
        console.print("  [bold]unjiggle suggest[/bold]         Interactive walkthrough with apply")
        console.print("  [bold]unjiggle report[/bold]          Generate shareable report card")
        console.print()
        console.print("  [bold magenta]Shareable diagnostics:[/bold magenta]")
        console.print("  [bold]unjiggle mirror[/bold]           Personality roast from your app collection")
        console.print("  [bold]unjiggle obituary[/bold]         Eulogies for your dead apps")
        console.print("  [bold]unjiggle swipetax[/bold]         How many swipes your layout wastes")
        console.print()
        console.print(f"  [dim]Separate native Mac app → {WEBSITE_URL}[/dim]")
        console.print(f"  [dim]Star us on GitHub → {GITHUB_URL}[/dim]\n")


@main.command()
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], help="API key (auto-detected)")
@click.option("--model", default=None, help="Model override")
def go(api_key: str | None, model: str | None):
    """Full experience: scan → score → AI analysis → share card. One command."""
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.scoring import compute_score

    console.print("\n[bold]Unjiggle[/bold] — Let's see your phone.\n")

    # Connect
    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] Connect via USB and tap Trust.\n{e}")
        sys.exit(1)

    console.print(f"  Device: [cyan]{device.name}[/cyan] ({device.model}, iOS {device.ios_version})\n")

    # Read layout
    layout = read_layout(lockdown)
    console.print(f"  [bold]{layout.total_apps}[/bold] apps across [bold]{layout.page_count}[/bold] pages")
    console.print(f"  {len(layout.dock)} dock items, {len(layout.all_folders())} folders\n")

    # Fetch metadata
    console.print("[dim]Looking up your apps...[/dim]")
    from rich.progress import Progress
    with Progress() as progress:
        task = progress.add_task("Fetching metadata...", total=len(layout.all_bundle_ids))
        metadata = enrich_layout(layout, lambda done, total: progress.update(task, completed=done))

    # Score
    score = compute_score(layout, metadata)
    console.print(f"\n  Organization Score: [bold]{score.total:.0f}/100[/bold] — {score.label}\n")

    # Archetype assignment (always works, no API key needed)
    from unjiggle.archetypes import assign_archetype
    archetype, tagline = assign_archetype(layout, metadata)
    personality = tagline
    observations_text = []

    console.print(f"  [bold magenta]{archetype}[/bold magenta]")
    console.print(f"  [dim]{tagline}[/dim]\n")

    # Swipe Tax (always works, no API key needed)
    from unjiggle.swipetax import compute_swipe_tax
    tax = compute_swipe_tax(layout, metadata)
    if tax.savings > 0:
        console.print(f"  [bold yellow]Swipe Tax:[/bold yellow] {tax.headline}")
        if tax.worst_offenders:
            worst = tax.worst_offenders[0]
            console.print(f"  [dim]Worst offender: {worst.name} on page {worst.page} ({worst.annual_wasted_swipes:,} wasted swipes/yr)[/dim]")
        console.print("  [dim]Run [bold]unjiggle swipetax[/bold] for the full breakdown.[/dim]\n")

    # AI analysis (optional, needs API key)
    if api_key:
        try:
            from unjiggle.analyzer import analyze as run_analysis
            console.print("[dim]Running AI analysis for deeper insights...[/dim]\n")
            result = run_analysis(layout, metadata, score, api_key=api_key, model=model)
            archetype = result.archetype
            personality = result.personality or tagline
            observations_text = [obs.narrative for obs in result.observations]

            console.print(f"  [bold magenta]{archetype}[/bold magenta]\n")
            for i, obs in enumerate(result.observations[:3]):
                console.print(f"  {obs.narrative}\n")
            if len(result.observations) > 3:
                console.print(f"  [dim]...and {len(result.observations) - 3} more insights in the full report.[/dim]\n")
            if result.personality:
                console.print(f"  [italic dim]{result.personality}[/italic dim]\n")
        except ImportError:
            console.print("[dim]Install AI extras for deeper analysis: pip install unjiggle[ai][/dim]\n")
        except (LLMError, *provider_api_errors()) as e:
            # The offline archetype above stands in when the model gives no usable
            # answer or the API call fails (no access to the model, rate limits,
            # overload, network), so the share card and report still get made.
            console.print(f"[dim]AI analysis unavailable: {e}[/dim]\n")
    else:
        console.print("[dim]Tip: Set ANTHROPIC_API_KEY or OPENAI_API_KEY for AI-powered observations.[/dim]\n")

    # Generate share card + full report
    from unjiggle.visualize import generate_report, generate_share_card, save_report

    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')

    share_html = generate_share_card(layout, metadata, score, archetype=archetype, personality=personality)
    share_path = UNJIGGLE_DIR / "reports" / f"share-{timestamp}.html"
    save_report(share_html, share_path)

    report_html = generate_report(
        layout, metadata, score,
        archetype=archetype, observations=observations_text, personality=personality,
    )
    report_path = UNJIGGLE_DIR / "reports" / f"report-{timestamp}.html"
    save_report(report_html, report_path)

    # Open share card
    import webbrowser
    webbrowser.open(f"file://{share_path.resolve()}")

    console.print("  [green]Share card opened in browser.[/green]")
    console.print(f"  [dim]Full report: {report_path}[/dim]\n")

    # The funnel
    console.print("  ─────────────────────────────────────────")
    console.print()
    console.print("  [bold]What's next?[/bold]")
    console.print("    🔧 [bold]unjiggle suggest[/bold] to fix your layout with AI")
    console.print("    🪞 [bold]unjiggle mirror[/bold] for your personality roast")
    console.print("    ⚰️  [bold]unjiggle obituary[/bold] for eulogies of your dead apps")
    console.print(f"    ⭐ Star us: {GITHUB_URL}")
    console.print()
    console.print("  [dim]A separate native Mac app uses this engine for live preview and before/after flows.[/dim]")
    console.print(f"  [dim]Sign up: {WEBSITE_URL}[/dim]\n")

    # Analytics opt-in (once, first run only)
    from unjiggle.telemetry import prompt_analytics_opt_in, send_event
    prompt_analytics_opt_in(console)
    send_event("go", {
        "app_count": layout.total_apps,
        "page_count": layout.page_count,
        "folder_count": len(layout.all_folders()),
        "score": round(score.total),
        "archetype": archetype,
        "has_api_key": bool(api_key),
    })


@main.command()
def scan():
    """Read and display your iPhone's home screen layout."""
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout

    console.print("\n[bold]Unjiggle[/bold] — Scanning your iPhone...\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] Connect via USB and tap Trust.\n{e}")
        sys.exit(1)

    console.print(f"  Device: [cyan]{device.name}[/cyan] ({device.model})")
    console.print(f"  iOS:    [cyan]{device.ios_version}[/cyan]")
    console.print(f"  UDID:   [dim]{device.udid}[/dim]\n")

    layout = read_layout(lockdown)
    console.print(f"  Pages:  [yellow]{layout.page_count}[/yellow]")
    console.print(f"  Apps:   [yellow]{layout.total_apps}[/yellow]")
    console.print(f"  Dock:   [yellow]{len(layout.dock)}[/yellow] items")
    console.print(f"  App Library: [yellow]{len(layout.ignored)}[/yellow] hidden apps\n")

    console.print("[dim]Fetching app metadata from iTunes...[/dim]")
    with Progress() as progress:
        task = progress.add_task("Looking up apps...", total=len(layout.all_bundle_ids))
        metadata = enrich_layout(layout, lambda done, total: progress.update(task, completed=done))

    # Display pages
    for i, page in enumerate(layout.pages):
        table = Table(title=f"Page {i + 1}", show_header=False, box=None, padding=(0, 2))
        for _ in range(4):
            table.add_column(width=20)

        row = []
        for item in page:
            if item.is_app:
                meta = metadata.get(item.app.bundle_id, {})
                cat = meta.get("super_category", "?")
                name = meta.get("name", item.app.bundle_id.split(".")[-1])
                row.append(f"[{_cat_color(cat)}]{name}[/]")
            elif item.is_folder:
                app_count = sum(len(p) for p in item.folder.pages)
                row.append(f"[bold]📁 {item.folder.display_name}[/bold] ({app_count})")
            elif item.is_widget:
                row.append("[dim]⬛ Widget[/dim]")

            if len(row) == 4:
                table.add_row(*row)
                row = []

        if row:
            while len(row) < 4:
                row.append("")
            table.add_row(*row)

        console.print(table)
        console.print()

    console.print("[green]Scan complete.[/green]")
    console.print("  Next: [bold]unjiggle score[/bold] to see your organization score")
    console.print("  Or:   [bold]unjiggle go[/bold] for the full experience (scan → score → AI → share card)\n")


@main.command()
def score():
    """Score your home screen organization (0-100)."""
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.scoring import compute_score

    console.print("\n[bold]Unjiggle[/bold] — Scoring your layout...\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    layout = read_layout(lockdown)
    metadata = enrich_layout(layout)
    breakdown = compute_score(layout, metadata)

    console.print(f"  [bold]Organization Score: {breakdown.total:.0f}/100[/bold] — {breakdown.label}\n")
    console.print(f"  Page Efficiency:    {breakdown.page_efficiency:.0f}/100 (weight 30%)")
    console.print(f"  Category Coherence: {breakdown.category_coherence:.0f}/100 (weight 30%)")
    console.print(f"  Folder Usage:       {breakdown.folder_usage:.0f}/100 (weight 20%)")
    console.print(f"  Dock Quality:       {breakdown.dock_quality:.0f}/100 (weight 20%)")
    console.print()
    console.print("  Next: [bold]unjiggle analyze[/bold] for AI-powered insights")
    console.print("  Or:   [bold]unjiggle suggest[/bold] to fix it interactively\n")


@main.command()
def backup():
    """Backup your current home screen layout."""
    from unjiggle.device import connect, read_layout
    from unjiggle.safety import verified_backup

    console.print("\n[bold]Unjiggle[/bold] — Backing up layout...\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    try:
        layout = read_layout(lockdown)
        path = verified_backup(lockdown, layout)
    except Exception as error:
        console.print(f"  Backup failed: {error}", markup=False, soft_wrap=True)
        sys.exit(1)
    console.print(f"  [green]Saved to:[/green] {path}\n")


@main.command()
@click.argument("backup_file", type=click.Path(exists=True), required=False)
def restore(backup_file: str | None):
    """Restore a previously backed up layout. If no file specified, shows available backups."""
    from unjiggle.device import connect
    from unjiggle.safety import list_backups, restore_from_backup

    console.print("\n[bold]Unjiggle[/bold] — Restore\n")

    if not backup_file:
        backups = list_backups()
        if not backups:
            console.print("  No backups found. Run [bold]unjiggle backup[/bold] first.\n")
            return
        console.print("  Available backups (newest first):\n")
        for i, bp in enumerate(backups[:10]):
            size = bp.stat().st_size
            console.print(f"    {i + 1}. {bp.name} ({size:,} bytes)")
        console.print(f"\n  Usage: [bold]unjiggle restore {backups[0]}[/bold]\n")
        return

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    console.print(f"  Device: [cyan]{device.name}[/cyan] (iOS {device.ios_version})\n")
    console.print("  [yellow]Restoring writes to your phone. iOS may add or move icons.[/yellow]")
    success = restore_from_backup(lockdown, Path(backup_file))
    console.print()
    if not success:
        sys.exit(1)


@main.command(name="pin-device")
def pin_device_command():
    """Use only the iPhone on the cable, until unpin-device.

    Every later command, and every program that uses these commands, then refuses any other
    iPhone. It also refuses the pinned iPhone over Wi-Fi. Reads only.
    """
    from unjiggle.device import pin_device

    try:
        device = pin_device()
    except Exception as e:
        console.print(f"  Not pinned: {e or type(e).__name__}.", style="red", markup=False, soft_wrap=True)
        sys.exit(1)
    console.print(f"  Pinned: {device.name} ({device.model}, iOS {device.ios_version})", markup=False, soft_wrap=True)
    console.print("  Every command uses only this iPhone, over the cable. To end this, run unjiggle unpin-device.")


@main.command(name="unpin-device")
def unpin_device_command():
    """Let commands use any iPhone again (see pin-device). Does not contact an iPhone."""
    from unjiggle.device import unpin_device

    console.print("  Unpinned." if unpin_device() else "  No iPhone was pinned.")


@main.command(name="safety-test")
@click.option("--write-roundtrip", is_flag=True, help="Also offer a write test that can change the layout. Requires confirmation.")
def safety_test(write_roundtrip: bool):
    """Check reads and backup without writing to the phone by default."""
    from unjiggle.device import WriteNotStarted, connect, read_layout
    from unjiggle.safety import test_restore_roundtrip, verified_backup

    console.print("\n[bold]Unjiggle[/bold] — Safety Test\n")
    console.print("  Read the layout and save a verified backup without writing to the phone.\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    console.print(f"  Device: [cyan]{device.name}[/cyan] (iOS {device.ios_version})\n")

    # Step 1: Verified backup
    console.print("  [bold]1. Creating verified backup...[/bold]")
    try:
        layout = read_layout(lockdown)
        backup_path = verified_backup(lockdown, layout)
        console.print(f"     [green]✓[/green] Backup saved: {backup_path}")
        console.print(f"     [green]✓[/green] {layout.page_count} pages, {layout.total_apps} apps captured\n")
    except Exception as e:
        console.print(f"     [red]✗ Backup failed: {e}[/red]\n")
        sys.exit(1)

    if not write_roundtrip:
        console.print("  [green bold]Read-only checks passed.[/green bold] The write path was not tested.")
        console.print("  This does not guarantee that applying or restoring a layout will succeed.\n")
        return

    console.print("  [yellow]This writes to your phone. iOS may add or move icons, even with unchanged input.[/yellow]")
    console.print("  A failed test does not undo the write. Restoring the backup may change the layout again.")
    if not click.confirm("  Write the current layout to your iPhone for this test?", default=False):
        console.print("  Write test cancelled. No device write was performed.\n")
        return

    console.print("  [bold]2. Round-trip test (write current layout back, read again)...[/bold]")
    try:
        success = test_restore_roundtrip(lockdown, backup_path)
    except WriteNotStarted as error:
        console.print(f"  Write test not started: {error}.", style="red", markup=False, soft_wrap=True)
        sys.exit(1)
    except Exception as error:
        console.print(f"  [red]Write test could not be verified: {error}[/red]")
        console.print("  The phone may have changed. Do not retry or restore automatically.")
        console.print(f"  Keep the backup at {backup_path}", markup=False, soft_wrap=True)
        sys.exit(1)
    console.print()

    if success:
        console.print("  [green bold]This write read back unchanged.[/green bold]")
        console.print("  This does not guarantee that another write or a later reboot will preserve the layout.")
        console.print(f"  Your backup is at: {backup_path}")
    else:
        console.print("  [red bold]Safety test failed.[/red bold]")
        console.print(f"  Keep the backup at {backup_path}. Stop further writes until the difference is understood.\n")
        sys.exit(1)


@main.command()
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], help="API key (Anthropic or OpenAI, auto-detected)")
@click.option("--model", default=None, help="Model override (auto-detected from API key)")
def analyze(api_key: str | None, model: str):
    """AI-powered analysis of your home screen."""
    from unjiggle.analyzer import analyze as run_analysis
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.scoring import compute_score

    if not api_key:
        console.print("[red]No API key found.[/red] Set ANTHROPIC_API_KEY or OPENAI_API_KEY, or pass --api-key.")
        sys.exit(1)

    console.print("\n[bold]Unjiggle[/bold] — AI Analysis...\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    console.print(f"  Device: [cyan]{device.name}[/cyan] ({device.model}, iOS {device.ios_version})\n")

    layout = read_layout(lockdown)
    console.print("[dim]Fetching app metadata...[/dim]")
    metadata = enrich_layout(layout)
    score = compute_score(layout, metadata)

    console.print(f"  Score: [bold]{score.total:.0f}/100[/bold] ({score.label})\n")
    console.print("[dim]Running AI analysis...[/dim]\n")

    result = run_analysis(layout, metadata, score, api_key=api_key, model=model)

    console.print(f"  [bold magenta]{result.archetype}[/bold magenta]\n")

    for i, obs in enumerate(result.observations):
        track_color = {"cleanup": "red", "organization": "blue", "optimization": "green"}.get(obs.track, "white")
        console.print(f"  [{track_color}]#{i + 1} [{obs.track.upper()}][/{track_color}] [bold]{obs.title}[/bold]")
        console.print(f"  {obs.narrative}\n")
        if obs.operations:
            for op in obs.operations:
                app_names = []
                for bid in op.bundle_ids[:5]:
                    meta = metadata.get(bid, {})
                    app_names.append(meta.get("name", bid.split(".")[-1]) if meta else bid.split(".")[-1])
                names_str = ", ".join(app_names)
                if len(op.bundle_ids) > 5:
                    names_str += f" +{len(op.bundle_ids) - 5} more"
                action_label = {
                    "delete": "[red]🙏 delete[/red]",
                    "move_to_app_library": "[yellow]📦 archive[/yellow]",
                    "move_to_page": "[blue]📄 move to page[/blue]",
                    "create_folder": "[green]📁 create folder[/green]",
                    "rename_folder": "[cyan]✏️  rename folder[/cyan]",
                    "move_to_folder": "[blue]📁 move to folder[/blue]",
                    "compact_to_single_page": "[magenta]📱 one-page rebuild[/magenta]",
                    "rebuild_pages": "[magenta]🎨 rebuild pages[/magenta]",
                }.get(op.action, op.action)
                console.print(f"    {action_label}: {names_str}")
                if op.gratitude:
                    console.print(f"    [dim italic]  \"{op.gratitude}\"[/dim italic]")
                if op.folder_name:
                    console.print(f"      → folder: {op.folder_name}")
            console.print()

    if result.personality:
        console.print(f"\n  [italic dim]{result.personality}[/italic dim]\n")

    console.print("[green]Analysis complete.[/green]")
    console.print("  Next: [bold]unjiggle suggest[/bold] to apply changes interactively")
    console.print("        [bold]unjiggle report --open[/bold] to generate your shareable report card\n")


@main.command()
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], help="API key (auto-detected)")
@click.option("--model", default=None, help="Model override (auto-detected)")
@click.option("--apply-all", is_flag=True, help="Apply all suggestions without stepping through (Just Fix It mode)")
def suggest(api_key: str | None, model: str, apply_all: bool):
    """AI-powered suggestions with live preview. Accept/skip each change."""
    from unjiggle.analyzer import LayoutOperation, analyze as run_analysis
    from unjiggle.device import connect, read_layout, write_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.scoring import compute_score

    if not api_key:
        console.print("[red]No API key found.[/red] Set ANTHROPIC_API_KEY or OPENAI_API_KEY, or pass --api-key.")
        sys.exit(1)

    console.print("\n[bold]Unjiggle[/bold] — Smart Suggestions...\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    layout = read_layout(lockdown)
    metadata = enrich_layout(layout)
    score_before = compute_score(layout, metadata)

    console.print(f"  Score: [bold]{score_before.total:.0f}/100[/bold] ({score_before.label})")
    console.print(f"  Pages: {layout.page_count}, Apps: {layout.total_apps}\n")
    console.print("[dim]Running AI analysis...[/dim]\n")

    result = run_analysis(layout, metadata, score_before, api_key=api_key, model=model)

    # Collect accepted operations
    accepted_ops = []
    current_preview = layout

    if apply_all:
        # Just Fix It mode: collect all operations
        for obs in result.observations:
            obs_preview, obs_effective_ops = _preview_effective_operations(current_preview, obs.operations)
            accepted_ops.extend(obs_effective_ops)
            current_preview = obs_preview
        console.print(f"  [bold]Just Fix It mode:[/bold] applying all {len(result.observations)} suggestions\n")
    else:
        # Stepwise mode
        for i, obs in enumerate(result.observations):
            track_color = {"cleanup": "red", "organization": "blue", "optimization": "green"}.get(obs.track, "white")
            console.print(f"  [{track_color}]#{i + 1}/{len(result.observations)} [{obs.track.upper()}][/{track_color}]")
            console.print(f"  [bold]{obs.title}[/bold]")
            console.print(f"  {obs.narrative}\n")

            if obs.operations:
                obs_preview, obs_effective_ops = _preview_effective_operations(current_preview, obs.operations)
                preview_score = compute_score(obs_preview, metadata)
                current_score = compute_score(current_preview, metadata)
                delta = preview_score.total - current_score.total
                delta_pages = obs_preview.page_count - current_preview.page_count
                changes, moved, archived, new_folders, summary = _derive_realized_changes(
                    current_preview, obs_preview, metadata, obs_effective_ops,
                )

                console.print(f"    Preview: score {current_score.total:.0f} → {preview_score.total:.0f} ({'+' if delta >= 0 else ''}{delta:.0f})")
                if delta_pages != 0:
                    console.print(f"    Pages: {'+' if delta_pages >= 0 else ''}{delta_pages}")
                if changes:
                    console.print(f"    {summary}")
                else:
                    console.print("    No additional effect from this step.")
                console.print()
            else:
                obs_preview = current_preview
                obs_effective_ops = []

            # For cleanup observations with delete actions, offer granular choices
            has_deletes = any(op.action == "delete" for op in obs.operations)
            if has_deletes and obs.track == "cleanup":
                console.print("    For each app:")
                kept_ops = []
                for op in obs.operations:
                    if op.action == "delete":
                        for bid in op.bundle_ids:
                            meta = metadata.get(bid, {})
                            name = meta.get("name", bid.split(".")[-1]) if meta else bid.split(".")[-1]
                            if op.gratitude:
                                console.print(f"\n    [bold]{name}[/bold]")
                                console.print(f"    [dim italic]\"{op.gratitude}\"[/dim italic]")
                            choice = click.prompt(
                                "    [D]elete / [A]rchive / [K]eep",
                                type=click.Choice(["d", "a", "k"], case_sensitive=False),
                                default="d",
                            )
                            if choice.lower() == "d":
                                kept_ops.append(LayoutOperation(action="delete", bundle_ids=[bid], gratitude=op.gratitude))
                                console.print(f"    [red]Goodbye, {name}.[/red]")
                            elif choice.lower() == "a":
                                kept_ops.append(LayoutOperation(action="move_to_app_library", bundle_ids=[bid]))
                                console.print("    [yellow]Archived.[/yellow]")
                            else:
                                console.print("    [dim]Kept.[/dim]")
                    else:
                        kept_ops.append(op)
                obs_preview, obs_effective_ops = _preview_effective_operations(current_preview, kept_ops)
                accepted_ops.extend(obs_effective_ops)
                current_preview = obs_preview
                console.print()
            else:
                choice = click.prompt(
                    "    [A]pply / [S]kip / [Q]uit",
                    type=click.Choice(["a", "s", "q"], case_sensitive=False),
                    default="a",
                )

                if choice.lower() == "a":
                    accepted_ops.extend(obs_effective_ops)
                    current_preview = obs_preview
                    console.print("    [green]Applied.[/green]\n")
                elif choice.lower() == "q":
                    console.print("    [yellow]Stopped.[/yellow]\n")
                    break
                else:
                    console.print("    [dim]Skipped.[/dim]\n")

    if not accepted_ops:
        console.print("  No changes to apply.\n")
        return

    # The write applies all accepted operations together, then cleans up. The summary
    # shows that result, which can differ from the step-by-step previews above.
    modified_raw, final_preview, write_problem = _prepare_write(layout, accepted_ops)
    final_score = compute_score(final_preview, metadata)
    _changes, _moved, _archived, _new_folders, summary = _derive_realized_changes(
        layout, final_preview, metadata, accepted_ops,
    )

    console.print("\n  [bold]Summary:[/bold]")
    console.print(f"    Score: {score_before.total:.0f} → {final_score.total:.0f}")
    console.print(f"    Pages: {layout.page_count} → {final_preview.page_count}")
    console.print(f"    Operations: {len(accepted_ops)}")
    console.print(f"    {summary}")

    if result.personality:
        console.print(f"\n  [italic dim]{result.personality}[/italic dim]")

    console.print()
    if write_problem:
        console.print(f"  [red]Not written:[/red] {write_problem}. No changes made.\n")
        return
    if _layout_signature(final_preview) == _layout_signature(layout):
        console.print("  [yellow]Nothing left to apply.[/yellow]\n")
        return
    if click.confirm("  Apply these changes to your iPhone?", default=True):
        from unjiggle.device import WriteNotStarted, installed_apps_for_write, state_for_write
        from unjiggle.safety import pre_write_safety_check

        try:
            installed = installed_apps_for_write(lockdown, layout)
        except WriteNotStarted as error:
            console.print(f"  Not written: {error}.\n", markup=False, soft_wrap=True)
            return
        safe, backup_path = pre_write_safety_check(lockdown, layout)
        if not safe:
            console.print("  [red]Backup check failed. No changes made.[/red]\n")
            return

        # Write the checked raw state to the device
        write_layout(lockdown, state_for_write(modified_raw, installed))

        # Verify the write took effect
        from unjiggle.device import read_layout as re_read
        verify = re_read(lockdown)
        ios_added = _read_back_check(verify, final_preview, before=layout)
        if ios_added is None:
            console.print("  [red]Write verification failed.[/red] The device layout did not match the preview.\n")
            return
        if ios_added and installed is not None:
            _print_ios_added(ios_added, "preview", console)
            console.print("  [red]Write verification failed.[/red] iOS put App Library apps on the home screen.")
            console.print(f"  Backup saved at: {backup_path}\n", markup=False, soft_wrap=True)
            return
        console.print(f"  [dim]Verifying write... {verify.page_count} pages, {verify.total_apps} apps read back.[/dim]")
        if ios_added:
            _print_ios_added(ios_added, "preview", console)

        console.print("\n  [green bold]Done![/green bold] Your iPhone has been reorganized.")
        console.print(f"  Backup saved at: {backup_path}", markup=False, soft_wrap=True)
        console.print("  Restoring may also add or move icons. It is not a guaranteed undo.")
        console.print()
        console.print("  [bold]Share your transformation:[/bold]")
        console.print("    [bold]unjiggle report --open[/bold] to generate a before/after share card")
        console.print()
        console.print("  [dim]Love Unjiggle? A separate native Mac app builds on this engine.[/dim]")
        console.print(f"  [dim]Sign up: {WEBSITE_URL}  |  Star us: {GITHUB_URL}[/dim]\n")
    else:
        console.print("  [yellow]Cancelled.[/yellow] No changes made.\n")


@main.command()
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], help="API key (auto-detected)")
@click.option("--model", default=None, help="Model override (auto-detected)")
@click.option("--output", "-o", type=click.Path(), help="Output path for HTML report")
@click.option("--open", "open_browser", is_flag=True, help="Open the report in your browser")
def report(api_key: str | None, model: str, output: str | None, open_browser: bool):
    """Generate a shareable HTML report card with AI personality narrative."""
    from unjiggle.analyzer import analyze as run_analysis
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.scoring import compute_score
    from unjiggle.visualize import generate_report, save_report

    console.print("\n[bold]Unjiggle[/bold] — Generating Report...\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    layout = read_layout(lockdown)
    console.print("[dim]Fetching app metadata...[/dim]")
    metadata = enrich_layout(layout)
    score = compute_score(layout, metadata)

    observations_text = []
    archetype = "The Collector"
    personality = None

    if api_key:
        console.print("[dim]Running AI analysis...[/dim]")
        result = run_analysis(layout, metadata, score, api_key=api_key, model=model)
        archetype = result.archetype
        personality = result.personality
        observations_text = [obs.narrative for obs in result.observations]
    else:
        console.print("[dim]No API key — generating report without AI narrative.[/dim]")

    # Generate both full report and share card
    from unjiggle.visualize import generate_share_card

    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')

    # Share card (1080x1350, Wrapped-style)
    share_html = generate_share_card(
        layout, metadata, score,
        archetype=archetype,
        personality=personality,
    )
    share_path = UNJIGGLE_DIR / "reports" / f"share-{timestamp}.html"
    save_report(share_html, share_path)

    # Full report (detailed)
    html = generate_report(
        layout, metadata, score,
        archetype=archetype,
        observations=observations_text,
        personality=personality,
    )
    out_path = Path(output) if output else UNJIGGLE_DIR / "reports" / f"report-{timestamp}.html"
    save_report(html, out_path)

    console.print(f"\n  [green]Share card:[/green] {share_path}")
    console.print(f"  [green]Full report:[/green] {out_path}")

    if open_browser:
        import webbrowser
        webbrowser.open(f"file://{share_path.resolve()}")
        console.print("  [dim]Opened share card in browser.[/dim]")

    console.print()
    console.print("  [bold]Share it:[/bold] Screenshot the card and post it!")
    console.print("  [bold]Fix it:[/bold]  [bold]unjiggle suggest[/bold] to apply AI recommendations")
    console.print()
    console.print("  [dim]Love Unjiggle? A separate native Mac app builds on this engine.[/dim]")
    console.print(f"  [dim]Sign up: {WEBSITE_URL}  |  Star us: {GITHUB_URL}[/dim]\n")


@main.command()
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], help="API key (auto-detected)")
@click.option("--model", default=None, help="Model override")
def mirror(api_key: str | None, model: str | None):
    """Personality roast: what your app collection says about you."""
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.mirror import generate_mirror
    from unjiggle.scoring import compute_score

    console.print("\n[bold]Unjiggle[/bold] — Personality Mirror\n")
    console.print("  [dim]Scanning your apps...[/dim]\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    layout = read_layout(lockdown)
    metadata = enrich_layout(layout)
    score = compute_score(layout, metadata)

    console.print("[dim]Generating your personality profile...[/dim]\n")
    result = generate_mirror(layout, metadata, score, api_key=api_key, model=model)

    # The roast
    console.print("  [bold magenta]The Roast[/bold magenta]\n")
    console.print(f"  {result.roast}\n")

    # Life phases
    if result.phases:
        console.print("  [bold cyan]Life Phases Detected[/bold cyan]\n")
        for phase in result.phases:
            console.print(f"  [bold]{phase.name}[/bold]")
            console.print(f"  {phase.narrative}")
            console.print(f"  [dim]Evidence: {', '.join(phase.apps[:5])}[/dim]\n")

    # Contradictions
    if result.contradictions:
        console.print("  [bold yellow]Contradictions[/bold yellow]\n")
        for c in result.contradictions:
            console.print(f"  [bold]{c.tension}[/bold]")
            console.print(f"  {c.roast}")
            console.print(f"  [dim]{', '.join(c.apps_a[:3])} vs. {', '.join(c.apps_b[:3])}[/dim]\n")

    # Guilty pleasure
    if result.guilty_pleasure:
        console.print("  [bold red]Guilty Pleasure[/bold red]")
        console.print(f"  {result.guilty_pleasure}\n")

    # Tweetable one-liner
    console.print("  ─────────────────────────────────────────")
    console.print(f"\n  [italic]\"{result.one_line}\"[/italic]\n")

    # Upsell when using rule-based fallback
    if not api_key:
        console.print("  ─────────────────────────────────────────")
        console.print("  Want a sharper roast? With a free API key, the mirror references")
        console.print("  your specific apps by name and finds contradictions you didn't")
        console.print("  know you had. [dim]Get a key at anthropic.com → set ANTHROPIC_API_KEY[/dim]\n")

    # Generate share card → clipboard
    from unjiggle.cards import generate_mirror_card, save_card
    from unjiggle.render import copy_text, export_card

    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    card_html = generate_mirror_card(layout, metadata, result)
    card_path = UNJIGGLE_DIR / "reports" / f"mirror-{timestamp}.html"
    save_card(card_html, card_path)
    export_card(card_path, console)

    copy_text(result.one_line)
    console.print("  [dim]One-liner also copied — Cmd+V to tweet it.[/dim]")

    from unjiggle.telemetry import ask_did_share, send_event
    shared = ask_did_share(console)
    send_event("mirror", {"shared": shared or "skip", "has_api_key": bool(api_key)})
    console.print(f"  [dim]{WEBSITE_URL}[/dim]\n")


@main.command()
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], help="API key (auto-detected)")
@click.option("--model", default=None, help="Model override")
def obituary(api_key: str | None, model: str | None):
    """Eulogies for your dead apps. RIP."""
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.obituary import generate_obituaries

    console.print("\n[bold]Unjiggle[/bold] — The Digital Graveyard\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    layout = read_layout(lockdown)
    console.print("[dim]Fetching app metadata...[/dim]")
    metadata = enrich_layout(layout)

    console.print("[dim]Identifying dead apps and writing eulogies...[/dim]\n")
    result = generate_obituaries(layout, metadata, api_key=api_key, model=model)

    if not result.obituaries:
        console.print("  [green]No dead apps found.[/green] Your phone is pristine.\n")
        return

    console.print(f"  [bold]{result.total_dead} apps didn't make it.[/bold]\n")

    for i, obit in enumerate(result.obituaries):
        console.print(f"  [dim]{'─' * 50}[/dim]")
        console.print(f"  [bold]⚰️  {obit.app_name}[/bold]", end="")
        if obit.born:
            console.print(f" [dim]({obit.born} – {obit.died})[/dim]")
        else:
            console.print()
        console.print()
        console.print(f"  {obit.eulogy}")
        if obit.cause_of_death:
            console.print(f"  [dim italic]Cause of death: {obit.cause_of_death}[/dim italic]")
        if obit.survived_by:
            console.print(f"  [dim]Survived by: {obit.survived_by}[/dim]")
        console.print()

    # Summary + upsell
    console.print(f"  [dim]{'─' * 50}[/dim]")
    console.print(f"\n  [italic]\"{result.graveyard_summary}\"[/italic]\n")

    if not api_key:
        console.print("  Want funnier eulogies? With a free API key, each app gets a custom")
        console.print("  obituary with a cause of death and \"survived by\" line.")
        console.print("  [dim]Get a key at anthropic.com → set ANTHROPIC_API_KEY[/dim]\n")

    # Generate share card → clipboard
    from unjiggle.cards import generate_obituary_card, save_card
    from unjiggle.render import copy_text, export_card

    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    card_html = generate_obituary_card(layout, metadata, result)
    card_path = UNJIGGLE_DIR / "reports" / f"obituary-{timestamp}.html"
    save_card(card_html, card_path)
    export_card(card_path, console)

    copy_text(result.graveyard_summary)
    console.print("  [dim]Summary also copied — Cmd+V to tweet it.[/dim]")

    from unjiggle.telemetry import ask_did_share, send_event
    shared = ask_did_share(console)
    send_event("obituary", {"shared": shared or "skip", "dead_count": result.total_dead})
    console.print(f"  [dim]{WEBSITE_URL}[/dim]\n")


@main.command()
def swipetax():
    """Calculate the physical cost of your disorganized layout."""
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.swipetax import compute_swipe_tax

    console.print("\n[bold]Unjiggle[/bold] — Swipe Tax Calculator\n")

    try:
        lockdown, device = connect()
    except Exception as e:
        console.print(f"[red]No iPhone detected.[/red] {e}")
        sys.exit(1)

    layout = read_layout(lockdown)
    console.print("[dim]Fetching app metadata...[/dim]")
    metadata = enrich_layout(layout)

    tax = compute_swipe_tax(layout, metadata)

    console.print(f"\n  [bold yellow]{tax.headline}[/bold yellow]\n")
    console.print(f"  Current layout:  [red]{tax.total_annual_swipes:>8,} swipes/year[/red]")
    console.print(f"  Optimal layout:  [green]{tax.optimal_annual_swipes:>8,} swipes/year[/green]")
    console.print(f"  [bold]You could save:  {tax.savings:>8,} swipes/year[/bold]\n")

    if tax.worst_offenders:
        table = Table(title="Top Offenders", show_header=True, header_style="bold")
        table.add_column("App", style="bold")
        table.add_column("Page", justify="center")
        table.add_column("Swipes to Reach", justify="center")
        table.add_column("Wasted/Year", justify="right", style="red")

        for app in tax.worst_offenders:
            loc = f"{'📁 ' if app.in_folder else ''}Page {app.page}"
            table.add_row(
                app.name,
                loc,
                str(app.swipes_to_reach),
                f"{app.annual_wasted_swipes:,}",
            )
        console.print(table)
        console.print()

    # Generate share card → clipboard
    from unjiggle.cards import generate_swipetax_card, save_card
    from unjiggle.render import copy_text, export_card

    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    card_html = generate_swipetax_card(layout, metadata, tax)
    card_path = UNJIGGLE_DIR / "reports" / f"swipetax-{timestamp}.html"
    save_card(card_html, card_path)
    export_card(card_path, console)

    copy_text(tax.headline)
    console.print("  [dim]Headline also copied — Cmd+V to tweet it.[/dim]")

    from unjiggle.telemetry import ask_did_share, send_event
    shared = ask_did_share(console)
    send_event("swipetax", {"shared": shared or "skip", "savings": tax.savings})

    console.print("  [bold]Fix it:[/bold] [bold]unjiggle suggest[/bold] to reorganize with AI")
    console.print(f"  [dim]{WEBSITE_URL}[/dim]\n")


def _cat_color(category: str) -> str:
    colors = {
        "Social": "blue",
        "Entertainment": "magenta",
        "Games": "red",
        "Productivity": "green",
        "Utilities": "white",
        "Health": "bright_red",
        "Finance": "cyan",
        "Shopping": "bright_magenta",
        "News": "yellow",
        "Education": "bright_cyan",
        "Travel": "bright_magenta",
        "System": "dim",
        "Other": "dim",
    }
    return colors.get(category, "white")


@main.command()
def demo():
    """Try Unjiggle without a phone — see what the output looks like."""
    from unjiggle.models import AppItem, FolderItem, HomeScreenLayout, LayoutItem
    from unjiggle.scoring import compute_score
    from unjiggle.swipetax import compute_swipe_tax
    from unjiggle.mirror import generate_mirror
    from unjiggle.obituary import generate_obituaries

    console.print("\n[bold]Unjiggle[/bold] — Demo Mode\n")
    console.print("  [dim]Using a sample phone layout (no iPhone needed).[/dim]\n")

    # Build a realistic mock layout
    meta = {
        "com.apple.mobilesafari": {"name": "Safari", "super_category": "System", "last_updated": "2025-09-01T00:00:00Z", "description": "Web browser"},
        "com.burbn.instagram": {"name": "Instagram", "super_category": "Social", "last_updated": "2025-12-01T00:00:00Z", "description": "Photo sharing"},
        "com.spotify.client": {"name": "Spotify", "super_category": "Entertainment", "last_updated": "2025-12-01T00:00:00Z", "description": "Music streaming"},
        "com.zhiliaoapp.musically": {"name": "TikTok", "super_category": "Entertainment", "last_updated": "2025-12-01T00:00:00Z", "description": "Short video"},
        "com.slack.Slack": {"name": "Slack", "super_category": "Productivity", "last_updated": "2025-12-01T00:00:00Z", "description": "Team messaging"},
        "com.notion.Notion": {"name": "Notion", "super_category": "Productivity", "last_updated": "2025-12-01T00:00:00Z", "description": "Notes and docs"},
        "com.headspace.headspace": {"name": "Headspace", "super_category": "Health", "last_updated": "2025-06-01T00:00:00Z", "description": "Meditation"},
        "com.calm.Calm": {"name": "Calm", "super_category": "Health", "last_updated": "2025-05-01T00:00:00Z", "description": "Meditation and sleep"},
        "com.wakingup.app": {"name": "Waking Up", "super_category": "Health", "last_updated": "2025-03-01T00:00:00Z", "description": "Mindfulness"},
        "com.nike.nrc": {"name": "Nike Run Club", "super_category": "Health", "last_updated": "2025-10-01T00:00:00Z", "description": "Running tracker"},
        "com.duolingo.DuolingoMobile": {"name": "Duolingo", "super_category": "Education", "last_updated": "2025-10-01T00:00:00Z", "description": "Learn languages"},
        "com.rosettastone.rosettastone": {"name": "Rosetta Stone", "super_category": "Education", "last_updated": "2023-06-01T00:00:00Z", "description": "Language learning"},
        "com.memrise.app": {"name": "Memrise", "super_category": "Education", "last_updated": "2023-01-01T00:00:00Z", "description": "Learn with flashcards"},
        "com.robinhood.release": {"name": "Robinhood", "super_category": "Finance", "last_updated": "2025-12-01T00:00:00Z", "description": "Stock trading"},
        "com.coinbase.Coinbase": {"name": "Coinbase", "super_category": "Finance", "last_updated": "2025-12-01T00:00:00Z", "description": "Crypto trading"},
        "com.mint.internal": {"name": "Mint", "super_category": "Finance", "last_updated": "2023-12-01T00:00:00Z", "description": "Budgeting (discontinued)"},
        "com.doordash.DoorDash": {"name": "DoorDash", "super_category": "Shopping", "last_updated": "2025-12-01T00:00:00Z", "description": "Food delivery"},
        "com.amazon.Amazon": {"name": "Amazon", "super_category": "Shopping", "last_updated": "2025-12-01T00:00:00Z", "description": "Online shopping"},
        "com.king.candycrush": {"name": "Candy Crush", "super_category": "Games", "last_updated": "2025-10-01T00:00:00Z", "description": "Match-three puzzle"},
        "com.nianticlabs.pokemongo": {"name": "Pokemon GO", "super_category": "Games", "last_updated": "2025-09-01T00:00:00Z", "description": "Catch Pokemon"},
        "com.darksky.weather": {"name": "Dark Sky", "super_category": "Utilities", "last_updated": "2022-01-01T00:00:00Z", "description": "Weather (discontinued by Apple)"},
        "com.clubhouse.app": {"name": "Clubhouse", "super_category": "Social", "last_updated": "2023-09-01T00:00:00Z", "description": "Audio chat rooms"},
        "com.purify.app": {"name": "Purify", "super_category": "Utilities", "last_updated": "2021-03-01T00:00:00Z", "description": "Ad blocker (discontinued)"},
    }

    def _a(bid):
        return LayoutItem(app=AppItem(bundle_id=bid))

    junk = [AppItem(bundle_id=bid) for bid in ["com.darksky.weather", "com.clubhouse.app", "com.purify.app",
            "com.rosettastone.rosettastone", "com.memrise.app", "com.mint.internal",
            "com.duolingo.DuolingoMobile", "com.king.candycrush", "com.nianticlabs.pokemongo"]]

    layout = HomeScreenLayout(
        dock=[_a("com.apple.mobilesafari")],
        pages=[
            [_a("com.burbn.instagram"), _a("com.spotify.client"), _a("com.zhiliaoapp.musically")],
            [_a("com.slack.Slack"), _a("com.notion.Notion")],
            [_a("com.headspace.headspace"), _a("com.calm.Calm"), _a("com.wakingup.app"), _a("com.nike.nrc")],
            [_a("com.robinhood.release"), _a("com.coinbase.Coinbase"), _a("com.doordash.DoorDash"), _a("com.amazon.Amazon")],
            [LayoutItem(folder=FolderItem(display_name="Stuff", pages=[junk]))],
        ],
    )

    # Score
    score = compute_score(layout, meta)
    console.print(f"  Organization Score: [bold]{score.total:.0f}/100[/bold] — {score.label}\n")

    from unjiggle.archetypes import assign_archetype
    archetype, tagline = assign_archetype(layout, meta)
    console.print(f"  [bold magenta]{archetype}[/bold magenta]")
    console.print(f"  [dim]{tagline}[/dim]\n")

    # Swipe Tax
    tax = compute_swipe_tax(layout, meta)
    console.print(f"  [bold yellow]Swipe Tax:[/bold yellow] {tax.headline}\n")

    # Mirror (rule-based, no API key)
    mirror = generate_mirror(layout, meta, score)
    console.print("  [bold cyan]Personality Mirror[/bold cyan]\n")
    console.print(f"  {mirror.roast}\n")
    if mirror.one_line:
        console.print(f"  [italic]\"{mirror.one_line}\"[/italic]\n")

    # Obituary (rule-based, no API key)
    obits = generate_obituaries(layout, meta)
    if obits.obituaries:
        console.print(f"  [bold]Digital Graveyard[/bold] — {obits.total_dead} apps didn't make it.\n")
        for obit in obits.obituaries[:3]:
            console.print(f"  [bold]⚰️  {obit.app_name}[/bold]")
            console.print(f"  {obit.eulogy}\n")

    console.print("  ─────────────────────────────────────────\n")
    console.print("  [bold]That was demo mode.[/bold] To scan your actual phone:\n")
    console.print("    1. Connect your iPhone via USB")
    console.print("    2. [bold]unjiggle go[/bold]\n")
    console.print("  [dim]With a free API key from anthropic.com, the roasts and obituaries[/dim]")
    console.print("  [dim]get much sharper — personal, witty, and specific to your apps.[/dim]\n")
    console.print(f"  [dim]{WEBSITE_URL}[/dim]\n")


# ---------------------------------------------------------------------------
# JSON API command group — structured output for external clients (no Rich, no TTY)
#
# A client starts `unjiggle json <command>`, writes the payload (or nothing) to stdin
# and closes it, then decodes stdout. So a json command asks no question, and stdout
# gets exactly one JSON document: _json_out() or _json_err(). All other text (the Rich
# consoles, click.echo, print, a library) goes to stderr (see _stdout_to_stderr and
# _JsonCommand, the class of each command of the json group).
# ---------------------------------------------------------------------------

# The version of the `unjiggle json` contract. A client that bundles the engine can
# require a minimum version before it ships (the package version does not change with
# each contract change).
# 2: every json command asks no question and writes one JSON document to stdout (also
#    for an error that it does not catch). json apply has no round trip, takes the
#    snapshot_id of the preview, and names the backup in an error after the write.
#    json restore refuses a backup with no apps and returns undo_backup.
# A new optional key does not change the version. For example, json apply and json
# restore add "ios_added" only when iOS added apps to the home screen at the write. On
# iOS 27, that is an error, and the error has "ios_added". On iOS 27, json restore adds
# "taken_off_home_screen" only when an app left the home screen, also to the error of a
# failed read-back check.
JSON_CONTRACT = 2

# The real stdout while a json command runs. None outside a json command.
_json_stdout = None

# Progress text of a json command, for example from safety.verified_backup().
_err_console = Console(stderr=True)


@contextlib.contextmanager
def _stdout_to_stderr():
    """Send everything that writes to sys.stdout to stderr until the json command ends.

    Only _json_out() and _json_err() write to the real stdout. The Rich consoles and
    click.echo find sys.stdout when they write, so they also follow the swap.
    """
    global _json_stdout
    real_stdout, outer = sys.stdout, _json_stdout
    _json_stdout = real_stdout
    sys.stdout = sys.stderr
    try:
        yield
    finally:
        sys.stdout = real_stdout
        _json_stdout = outer


class _JsonCommand(click.Command):
    """A json command: its body runs in _stdout_to_stderr(). Its --help still goes to
    stdout, because click parses the arguments before it calls invoke().

    An exception that the body does not catch becomes {"error": ...} on stdout (exit
    code 1), with the traceback on stderr, so a client always gets a JSON document."""

    def invoke(self, ctx):
        with _stdout_to_stderr():
            try:
                return super().invoke(ctx)
            except click.exceptions.Exit:
                raise
            except Exception as e:
                import traceback

                traceback.print_exc(file=sys.stderr)
                detail = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
                _json_err(f"Unexpected error: {detail}")


class _JsonGroup(click.Group):
    command_class = _JsonCommand


def _write_json_document(data: dict) -> None:
    text = _json.dumps(data, ensure_ascii=False)
    if _json_stdout is None:
        click.echo(text)
        return
    swapped = sys.stdout
    sys.stdout = _json_stdout
    try:
        click.echo(text)
    finally:
        sys.stdout = swapped


def _json_out(data: dict) -> None:
    """Write the JSON document of the command to stdout."""
    _write_json_document(data)


def _json_err(message: str, **extra) -> None:
    """Write {"error": message, **extra} to stdout, and the message to stderr, then exit
    with code 1.

    A client that reads only stderr after a non-zero exit still gets the message.
    """
    from unjiggle.device import PinnedDeviceError

    # Each command reports a failed connect() as "No iPhone detected". With a pin, another
    # iPhone can be there, so say why it is not used.
    if isinstance(sys.exc_info()[1], PinnedDeviceError):
        message = f"{message}. {sys.exc_info()[1]}"
    _write_json_document({"error": message, **extra})
    click.echo(message, err=True)
    sys.exit(1)


def _device_dict(device) -> dict:
    return {
        "name": device.name,
        "model": device.model,
        "ios_version": device.ios_version,
    }


def _layout_items_to_json(items, metadata: dict) -> list:
    """Convert layout items into tagged JSON for the client interface contract."""
    output = []
    for item in items:
        if item.is_app:
            meta = metadata.get(item.app.bundle_id, {})
            output.append({
                "type": "app",
                "app": {
                    "bundle_id": item.app.bundle_id,
                    "display_name": meta.get("name", item.app.bundle_id.split(".")[-1]) if meta else item.app.bundle_id.split(".")[-1],
                    "category": meta.get("super_category", "Other") if meta else "Other",
                },
            })
        elif item.is_folder:
            folder_pages = []
            for fpage in item.folder.pages:
                fpage_apps = []
                for app in fpage:
                    fmeta = metadata.get(app.bundle_id, {})
                    fpage_apps.append({
                        "bundle_id": app.bundle_id,
                        "display_name": fmeta.get("name", app.bundle_id.split(".")[-1]) if fmeta else app.bundle_id.split(".")[-1],
                        "category": fmeta.get("super_category", "Other") if fmeta else "Other",
                    })
                folder_pages.append(fpage_apps)
            output.append({
                "type": "folder",
                "folder": {
                    "display_name": item.folder.display_name,
                    "apps": folder_pages,
                },
            })
        elif item.is_widget:
            output.append({
                "type": "widget",
                "widget": {
                    "container_bundle_id": item.widget.container_bundle_id,
                    "grid_size": item.widget.grid_size.value,
                },
            })
    return output


def _layout_to_pages_json(layout, metadata: dict) -> list:
    """Convert layout pages to tagged JSON for the client interface contract."""
    return [_layout_items_to_json(page, metadata) for page in layout.pages]


def _layout_summary_to_json(layout, metadata: dict) -> dict:
    return {
        "total_apps": layout.total_apps,
        "page_count": layout.page_count,
        "folder_count": len(layout.all_folders()),
        "dock_items": len(layout.dock),
        "dock": _layout_items_to_json(layout.dock, metadata),
        "pages": _layout_to_pages_json(layout, metadata),
    }


def _operation_to_json(op) -> dict:
    op_dict = {
        "action": op.action,
        "bundle_ids": op.bundle_ids,
    }
    if op.target_page is not None:
        op_dict["target_page"] = op.target_page
    if op.folder_name is not None:
        op_dict["folder_name"] = op.folder_name
    if op.old_name is not None:
        op_dict["old_name"] = op.old_name
    if op.gratitude is not None:
        op_dict["gratitude"] = op.gratitude
    return op_dict


def _score_trend(before_score: int, after_score: int) -> str:
    if after_score > before_score:
        return "improved"
    if after_score < before_score:
        return "worse"
    return "neutral"


def _swipe_tax_to_json(tax) -> dict:
    worst = []
    for app in tax.worst_offenders:
        worst.append({
            "name": app.name,
            "bundle_id": app.bundle_id,
            "page": app.page,
            "in_folder": app.in_folder,
            "annual_wasted_swipes": app.annual_wasted_swipes,
        })
    return {
        "total_annual": tax.total_annual_swipes,
        "optimal_annual": tax.optimal_annual_swipes,
        "savings": tax.savings,
        "headline": tax.headline,
        "worst_offenders": worst,
    }


def _mirror_to_json(result) -> dict:
    return {
        "roast": result.roast,
        "phases": [
            {"name": p.name, "apps": p.apps, "narrative": p.narrative}
            for p in result.phases
        ],
        "contradictions": [
            {
                "tension": c.tension,
                "apps_a": c.apps_a,
                "apps_b": c.apps_b,
                "roast": c.roast,
            }
            for c in result.contradictions
        ],
        "guilty_pleasure": result.guilty_pleasure,
        "one_line": result.one_line,
    }


def _obituary_to_json(result) -> dict:
    return {
        "total_dead": result.total_dead,
        "obituaries": [
            {
                "app_name": o.app_name,
                "bundle_id": o.bundle_id,
                "born": o.born,
                "died": o.died,
                "cause_of_death": o.cause_of_death,
                "eulogy": o.eulogy,
                "survived_by": o.survived_by,
            }
            for o in result.obituaries
        ],
        "graveyard_summary": result.graveyard_summary,
    }


def _analysis_to_json(result) -> dict:
    observations = []
    for obs in result.observations:
        observations.append({
            "track": obs.track,
            "title": obs.title,
            "narrative": obs.narrative,
            "operations": [_operation_to_json(op) for op in obs.operations],
        })
    return {
        "observations": observations,
        "personality": result.personality,
        "archetype": result.archetype,
    }


@main.group(cls=_JsonGroup)
def json():
    """Machine-readable JSON output for external clients. No Rich formatting.

    Each command asks no question and writes exactly one JSON document to stdout. Other
    text goes to stderr. On failure the document is {"error": ...} and the exit code is 1.
    """


@json.command(name="status")
def json_status():
    """Check device connection. Returns JSON with connected status."""
    from unjiggle.device import connect

    try:
        _lockdown, device = connect()
    except Exception:
        _json_out({"connected": False})
        return
    _json_out({
        "connected": True,
        "device": _device_dict(device),
        # The same fields at the top level, for a client that reads them there.
        "device_name": device.name,
        "model": device.model,
        "ios_version": device.ios_version,
    })


@json.command(name="scan")
def json_scan():
    """Full layout data as JSON."""
    from unjiggle.device import connect, layout_parse_integrity, read_layout
    from unjiggle.itunes import enrich_layout

    try:
        lockdown, device = connect()
    except Exception:
        _json_err("No iPhone detected")

    layout = read_layout(lockdown)
    metadata = enrich_layout(layout)

    payload = {
        "device": _device_dict(device),
        "total_apps": layout.total_apps,
        "page_count": layout.page_count,
        "folder_count": len(layout.all_folders()),
        "dock_items": len(layout.dock),
        "dock": _layout_items_to_json(layout.dock, metadata),
        "pages": _layout_to_pages_json(layout, metadata),
        "parse_integrity": layout_parse_integrity(layout),
        # The layout signature alone omits SpringBoard's ignored list. Clients
        # need this raw fingerprint to bind a read-only library projection to
        # the same scan without making an unrelated move first.
        "source_raw_sha256": _raw_state_fingerprint(layout),
    }
    payload.update(_snapshot_metadata(layout))
    _json_out(payload)


@json.command(name="inventory")
def json_inventory():
    """Read installed app identities alongside a Home Screen snapshot; never write.

    Apps missing from the Home Screen are candidates for App Library, not proof
    that they are visible or addable there. Unknown Home Screen IDs are retained
    for callers to review instead of silently treating them as removable apps.
    """
    from unjiggle.device import connect, read_installed_apps, read_layout

    try:
        lockdown, device = connect()
    except Exception:
        _json_err("No iPhone detected")

    layout = read_layout(lockdown)
    inventory = read_installed_apps(lockdown, layout)
    payload = {
        "device": _device_dict(device),
        "apps": [
            {
                "bundle_id": app.bundle_id,
                "display_name": app.display_name,
                "on_home_screen": app.on_home_screen,
                "application_type": app.application_type,
            }
            for app in inventory.apps
        ],
        "unmatched_home_screen_ids": list(inventory.unmatched_home_screen_ids),
        # A displayIdentifier-only pinned icon takes a Home Screen slot, but is
        # fixed by the engine and cannot be matched to an installed app.
        "pinned_home_screen_ids": sorted(layout.pinned_ids() & set(inventory.unmatched_home_screen_ids)),
        "placeholder_home_screen_ids": list(inventory.placeholder_home_screen_ids),
    }
    payload.update(_snapshot_metadata(layout))
    _json_out(payload)


@json.command(name="app-context")
def json_app_context():
    """Look up optional App Store context for IDs supplied on stdin.

    This contacts Apple's lookup API for third-party IDs. Callers must obtain
    network consent; inventory and other offline commands never invoke it.
    No phone connection or device write is involved.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor

    import httpx

    from unjiggle.itunes import _load_cache, _save_cache, lookup_app

    try:
        request = _json.load(sys.stdin)
        ids = request["bundle_ids"]
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 400
                or any(not isinstance(item, str) or not 1 <= len(item) <= 512 for item in ids)
                or len(set(ids)) != len(ids) or set(request) != {"bundle_ids"}):
            raise ValueError("Invalid app IDs")
    except (ValueError, TypeError, KeyError, _json.JSONDecodeError):
        _json_err("Expected 1–400 unique app IDs in bundle_ids")

    cache = _load_cache()
    result = {bundle_id: None for bundle_id in ids}
    deadline = time.monotonic() + 45  # The Mac read command has a 60-second limit.
    with httpx.Client(timeout=2.0) as client:
        def fetch(bundle_id):
            # lookup_app mutates its cache. Keep work on separate dictionaries
            # so concurrent lookups cannot race on a shared cache.
            local = {bundle_id: cache[bundle_id]} if cache.get(bundle_id) is not None else {}
            metadata = lookup_app(bundle_id, local, client)
            return bundle_id, metadata

        with ThreadPoolExecutor(max_workers=16) as pool:
            for start in range(0, len(ids), 16):
                if time.monotonic() >= deadline:
                    break  # Unchecked apps stay unknown; never infer a purpose.
                for bundle_id, metadata in pool.map(fetch, ids[start:start + 16]):
                    if metadata and metadata.get("bundle_id") == bundle_id:
                        cache[bundle_id] = metadata
                        result[bundle_id] = {
                            "category": metadata["genre"],
                            "description": metadata["description"],
                        }
                    # Don't persist a failed or unavailable lookup as a
                    # permanent negative result (for example an offline Mac).
    _save_cache(cache)
    _json_out({"apps": result})


@json.command(name="icon")
@click.option("--bundle-id", required=True, help="Exact installed-app bundle identifier")
def json_icon(bundle_id: str):
    """Read one app icon from the connected iPhone as PNG; never change the layout.

    A missing icon is reported explicitly. An icon response alone does not prove
    that the app is visible in App Library or can be added to the Home Screen.
    """
    from unjiggle.device import connect, fetch_icon

    if not bundle_id.strip() or len(bundle_id) > 512:
        _json_err("Invalid app identifier")
    try:
        lockdown, _ = connect()
    except Exception:
        _json_err("No iPhone detected")

    png = fetch_icon(lockdown, bundle_id)
    if png is None:
        _json_out({"bundle_id": bundle_id, "png_base64": None})
        return
    if (not isinstance(png, bytes) or len(png) < 24 or len(png) > 1_000_000
            or not png.startswith(b"\x89PNG\r\n\x1a\n")
            or png[12:16] != b"IHDR"
            or int.from_bytes(png[16:20], "big") == 0
            or int.from_bytes(png[20:24], "big") == 0):
        _json_err("The iPhone returned an invalid or oversized app icon")
    _json_out({"bundle_id": bundle_id, "png_base64": base64.b64encode(png).decode("ascii")})


@json.command(name="diagnose")
def json_diagnose():
    """Score + archetype + swipe tax in one call."""
    from unjiggle.archetypes import assign_archetype
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.scoring import compute_score
    from unjiggle.swipetax import compute_swipe_tax

    try:
        lockdown, device = connect()
    except Exception:
        _json_err("No iPhone detected")

    layout = read_layout(lockdown)
    metadata = enrich_layout(layout)
    score = compute_score(layout, metadata)
    archetype, tagline = assign_archetype(layout, metadata)
    tax = compute_swipe_tax(layout, metadata)

    payload = {
        "score": {
            "total": round(score.total),
            "label": score.label,
            "page_efficiency": round(score.page_efficiency),
            "category_coherence": round(score.category_coherence),
            "folder_usage": round(score.folder_usage),
            "dock_quality": round(score.dock_quality),
        },
        "archetype": archetype,
        "tagline": tagline,
        "swipe_tax": _swipe_tax_to_json(tax),
    }
    payload.update(_snapshot_metadata(layout))
    _json_out(payload)


@json.command(name="mirror")
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], default=None)
@click.option("--model", default=None)
def json_mirror(api_key: str | None, model: str | None):
    """Personality roast as JSON."""
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.mirror import generate_mirror
    from unjiggle.scoring import compute_score

    try:
        lockdown, device = connect()
    except Exception:
        _json_err("No iPhone detected")

    layout = read_layout(lockdown)
    metadata = enrich_layout(layout)
    score = compute_score(layout, metadata)

    try:
        result = generate_mirror(layout, metadata, score, api_key=api_key, model=model)
    except Exception as e:
        _json_err(f"Mirror generation failed: {e}")

    _json_out(_mirror_to_json(result))


@json.command(name="obituary")
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], default=None)
@click.option("--model", default=None)
def json_obituary(api_key: str | None, model: str | None):
    """Dead app eulogies as JSON."""
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.obituary import generate_obituaries

    try:
        lockdown, device = connect()
    except Exception:
        _json_err("No iPhone detected")

    layout = read_layout(lockdown)
    metadata = enrich_layout(layout)

    try:
        result = generate_obituaries(layout, metadata, api_key=api_key, model=model)
    except Exception as e:
        _json_err(f"Obituary generation failed: {e}")

    _json_out(_obituary_to_json(result))


PRESET_CHOICES = ("focus", "relax", "minimal", "beautiful")

# Category priority tiers for preset-based transformations
_FOCUS_PAGE1_CATS = {"Productivity", "Utilities", "System", "Finance", "Education"}
_FOCUS_LATER_CATS = {"Social", "Entertainment", "Games"}
_RELAX_PAGE1_CATS = {"Entertainment", "Games", "Social"}
_RELAX_LATER_CATS = {"Productivity", "Finance", "Education"}
_MINIMAL_KEEP_CATS = {"Social", "Productivity", "Utilities", "System"}

# Color sort order for the "beautiful" preset (based on CATEGORY_COLORS hues)
_CATEGORY_COLOR_ORDER = [
    "Games",          # Red
    "Health",         # Orange
    "News",           # Yellow
    "Productivity",   # Green
    "Finance",        # Teal
    "Education",      # Cyan
    "Social",         # Blue
    "Entertainment",  # Purple
    "Travel",         # Violet
    "Shopping",       # Pink
    "Utilities",      # Gray
    "System",         # Dark gray
    "Other",          # Light gray
]


def _get_app_category(bundle_id: str, metadata: dict) -> str:
    """Get the super_category for a bundle_id from metadata."""
    meta = metadata.get(bundle_id, {})
    return meta.get("super_category", "Other") if meta else "Other"


def _get_app_name(bundle_id: str, metadata: dict) -> str:
    """Get the display name for a bundle_id from metadata."""
    meta = metadata.get(bundle_id, {})
    return meta.get("name", bundle_id.split(".")[-1]) if meta else bundle_id.split(".")[-1]


def _collect_all_apps_with_positions(layout, metadata: dict) -> list[dict]:
    """Build a list of the apps on the pages that a preset can move, with their
    current page, category and name. Each app is in the list once.

    Left out: the fixed icons (HomeScreenLayout.fixed_ids(): the pinned icons, and
    the apps with more than one icon), which no operation moves or removes and a
    rebuild keeps (see analyzer.rebuilt_pages), and the dock apps, also the ones in
    a dock folder (stylist.dock_bundle_ids): an operation that names an app takes it
    out of the dock.
    """
    from unjiggle.stylist import dock_bundle_ids

    skip = layout.fixed_ids() | dock_bundle_ids(layout)
    seen: set[str] = set()
    apps = []
    for page_idx, page in enumerate(layout.pages):
        for item in page:
            if item.is_app and (item.app.bundle_id in skip or item.app.bundle_id in seen):
                continue
            if item.is_app:
                bid = item.app.bundle_id
                seen.add(bid)
                apps.append({
                    "bundle_id": bid,
                    "name": _get_app_name(bid, metadata),
                    "category": _get_app_category(bid, metadata),
                    "from_page": page_idx + 1,  # 1-indexed for display
                })
            elif item.is_folder:
                for fpage in item.folder.pages:
                    for app in fpage:
                        if app.bundle_id in skip or app.bundle_id in seen:
                            continue
                        bid = app.bundle_id
                        seen.add(bid)
                        apps.append({
                            "bundle_id": bid,
                            "name": _get_app_name(bid, metadata),
                            "category": _get_app_category(bid, metadata),
                            "from_page": page_idx + 1,
                        })
    return apps


def _layout_app_locations(layout, metadata: dict) -> dict[str, dict]:
    """Index visible non-dock apps by bundle ID with page/folder metadata."""
    locations = {}
    for page_idx, page in enumerate(layout.pages, start=1):
        for item_idx, item in enumerate(page):
            if item.is_app:
                bid = item.app.bundle_id
                locations[bid] = {
                    "bundle_id": bid,
                    "app_name": _get_app_name(bid, metadata),
                    "page": page_idx,
                    "folder_name": None,
                    "item_index": item_idx,
                    "folder_page_index": -1,
                    "folder_item_index": -1,
                }
            elif item.is_folder:
                for folder_page_idx, folder_page in enumerate(item.folder.pages):
                    for folder_item_idx, app in enumerate(folder_page):
                        bid = app.bundle_id
                        locations[bid] = {
                            "bundle_id": bid,
                            "app_name": _get_app_name(bid, metadata),
                            "page": page_idx,
                            "folder_name": item.folder.display_name,
                            "item_index": item_idx,
                            "folder_page_index": folder_page_idx,
                            "folder_item_index": folder_item_idx,
                        }
    return locations


def _layout_signature(layout) -> str:
    """Stable signature for comparing predicted and realized layouts. A folder page
    with no app is left out (analyzer.folder_page_ids): the cleanup removes empty
    folder pages from the preview, and a folder page with only entries that the
    parser drops stays in the written state."""
    from unjiggle.analyzer import folder_page_ids

    dock = []
    for item in layout.dock:
        if item.is_app:
            dock.append(item.app.bundle_id)
        elif item.is_folder:
            dock.append({
                "folder": item.folder.display_name,
                "apps": folder_page_ids(item.folder),
            })
        elif item.is_widget:
            dock.append({
                "widget": item.widget.container_bundle_id,
                "size": item.widget.grid_size.value,
            })

    pages = []
    for page in layout.pages:
        page_items = []
        for item in page:
            if item.is_app:
                page_items.append(item.app.bundle_id)
            elif item.is_folder:
                page_items.append({
                    "folder": item.folder.display_name,
                    "apps": folder_page_ids(item.folder),
                })
            elif item.is_widget:
                page_items.append({
                    "widget": item.widget.container_bundle_id,
                    "size": item.widget.grid_size.value,
                })
        pages.append(page_items)

    return _json.dumps(
        {
            "dock": dock,
            "pages": pages,
            "ignored": sorted(layout.ignored),
        },
        sort_keys=True,
    )


def _raw_state_fingerprint(layout) -> str:
    """Bind a checked write to fields the parsed layout signature cannot see."""
    return hashlib.sha256(_json.dumps(layout.raw, sort_keys=True, default=str).encode()).hexdigest()


def _device_fingerprint(device) -> str | None:
    """Bind a checked recovery to one identified handset without exposing its UDID."""
    udid = getattr(device, "udid", None)
    if not isinstance(udid, str) or not udid or udid == "Unknown":
        return None
    return hashlib.sha256(udid.encode()).hexdigest()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_back_check(read_back, expected, before=None, *, apps_of_before: bool = True) -> list[dict] | None:
    """The read-back check after a write (json apply, json restore, `unjiggle suggest`).

    Returns [] when the phone reads back as ``expected`` (the same _layout_signature).
    Returns the apps that iOS added to the home screen at the write, when they are the
    only difference (see layout_engine.ios_added_apps; ``before`` is the layout before
    the write). Returns None for all other differences: then the check fails.
    """
    from unjiggle import layout_engine

    if _layout_signature(read_back) == _layout_signature(expected):
        return []
    # An empty list here would mean no difference, which the line above did not find.
    return layout_engine.ios_added_apps(read_back, expected, before, apps_of_before=apps_of_before) or None


def _json_installed_apps_for_write(lockdown, current, *, restoring=False):
    """device.installed_apps_for_write() for a json command. Call it before the verified
    backup, which ends with the last read of the layout. When it fails, the command
    stops here: no backup, no recovery journal and no write."""
    from unjiggle.device import WriteNotStarted, installed_apps_for_write

    try:
        return installed_apps_for_write(lockdown, current, restoring=restoring)
    except WriteNotStarted as error:
        _json_err(f"Not written: {error}.")


def _print_ios_added(added: list[dict], reference: str, out: Console) -> None:
    """Tell the owner about the apps that iOS added at the write (safety.print_ios_added)."""
    from unjiggle.safety import print_ios_added

    print_ios_added(added, reference, out)


def _snapshot_metadata(layout) -> dict:
    """Stable identity for one concrete layout snapshot."""
    signature = _layout_signature(layout)
    return {
        "layout_signature": signature,
        "snapshot_id": signature,
    }


def _change_sort_key(change: dict) -> tuple:
    return (
        change.get("from_page") or 10_000,
        change.get("to_page") or 10_000,
        change.get("folder_name") or "",
        change["app_name"],
    )


def _removed_action_lookup(operations: list) -> dict[str, str]:
    removed = {}
    for op in operations:
        if op.action in ("move_to_app_library", "delete"):
            for bid in op.bundle_ids:
                removed[bid] = op.action
    return removed


# A delete takes the icon off the home screen. Unjiggle does not uninstall the app.
DELETE_DETAIL = "The icon leaves the home screen. The app stays installed until you delete it."


def _gratitude_lookup(operations: list) -> dict[str, str]:
    return {
        bid: op.gratitude
        for op in operations if op.action == "delete" and op.gratitude
        for bid in op.bundle_ids
    }


def _build_transform_summary(moved: int, archived: int, new_folders: int) -> str:
    parts = []
    if moved:
        parts.append(f"Moved {moved} apps")
    if archived:
        parts.append(f"archived {archived}")
    if new_folders:
        parts.append(f"created {new_folders} folders")
    return ", ".join(parts) if parts else "No changes needed"


def _derive_realized_changes(layout, proposed_layout, metadata: dict, operations: list) -> tuple[list[dict], int, int, int, str]:
    """The changes that the preview shows, one for each app that moves or leaves.

    from_page and to_page count from 1, as the owner counts pages (to_page is None
    for an app that leaves the home screen). A delete also has "gratitude" and a
    "detail" line that says what the write does.
    """
    before_locations = _layout_app_locations(layout, metadata)
    after_locations = _layout_app_locations(proposed_layout, metadata)
    removed_actions = _removed_action_lookup(operations)
    gratitude = _gratitude_lookup(operations)
    changes = []

    ordered_before = sorted(before_locations.values(), key=lambda item: (
        item["page"],
        item["item_index"],
        item["folder_name"] or "",
        item["folder_page_index"],
        item["folder_item_index"],
        item["bundle_id"],
    ))

    for before in ordered_before:
        after = after_locations.get(before["bundle_id"])
        if after is None:
            change = {
                "action": removed_actions.get(before["bundle_id"], "move_to_app_library"),
                "bundle_id": before["bundle_id"],
                "app_name": before["app_name"],
                "from_page": before["page"],
                "to_page": None,
            }
            if change["action"] == "delete":
                line = gratitude.get(before["bundle_id"])
                change["detail"] = f"{line} {DELETE_DETAIL}" if line else DELETE_DETAIL
                if line:
                    change["gratitude"] = line
            changes.append(change)
            continue

        same_page = before["page"] == after["page"]
        same_folder = before["folder_name"] == after["folder_name"]
        if same_page and same_folder:
            continue

        if after["folder_name"] and not same_folder:
            changes.append({
                "action": "move_to_folder",
                "bundle_id": before["bundle_id"],
                "app_name": before["app_name"],
                "from_page": before["page"],
                "to_page": after["page"],
                "folder_name": after["folder_name"],
            })
        else:
            changes.append({
                "action": "move_to_page",
                "bundle_id": before["bundle_id"],
                "app_name": before["app_name"],
                "from_page": before["page"],
                "to_page": after["page"],
            })

    changes.sort(key=_change_sort_key)
    moved = sum(1 for change in changes if change["action"] in ("move_to_page", "move_to_folder"))
    archived = sum(1 for change in changes if change["action"] in ("move_to_app_library", "delete"))
    new_folders = max(len(proposed_layout.all_folders()) - len(layout.all_folders()), 0)
    summary = _build_transform_summary(moved, archived, new_folders)
    return changes, moved, archived, new_folders, summary


def _transform_preview_payload(
    intent: str,
    layout,
    metadata: dict,
    before_score: int,
    after_score: int,
    before_pages: int,
    after_pages: int,
    changes: list[dict],
    operations: list,
    proposed_layout=None,
    moved: int | None = None,
    archived: int | None = None,
    new_folders: int | None = None,
    summary: str | None = None,
) -> dict:
    if moved is None:
        moved = sum(1 for c in changes if c["action"] in ("move_to_page", "move_to_folder"))
    if archived is None:
        archived = sum(1 for c in changes if c["action"] in ("move_to_app_library", "delete"))
    if new_folders is None:
        new_folders = sum(1 for c in changes if c["action"] == "create_folder")
    if summary is None:
        summary = _build_transform_summary(moved, archived, new_folders)
    trend = _score_trend(before_score, after_score)

    payload = {
        "intent": intent,
        "before_score": before_score,
        "after_score": after_score,
        "score_delta": after_score - before_score,
        "score_trend": trend,
        "score_improved": trend == "improved",
        "before_pages": before_pages,
        "after_pages": after_pages,
        "moved": moved,
        "archived": archived,
        "new_folders": new_folders,
        "changes": changes,
        "operations": [_operation_to_json(op) for op in operations],
        "summary": summary,
        "current_layout": _layout_summary_to_json(layout, metadata),
    }
    if proposed_layout is not None:
        payload["proposed_layout"] = _layout_summary_to_json(proposed_layout, metadata)
    return payload


def _resolve_transform_preview(intent: str, layout, metadata: dict, score, operations: list) -> dict:
    from unjiggle.analyzer import preview_operations
    from unjiggle.scoring import compute_score

    before_score = round(score.total)
    before_pages = layout.page_count

    if operations:
        proposed_layout = preview_operations(layout, operations)
        changes, moved, archived, new_folders, summary = _derive_realized_changes(
            layout, proposed_layout, metadata, operations,
        )
        after_breakdown = compute_score(proposed_layout, metadata)
        after_score = round(after_breakdown.total)
        after_pages = proposed_layout.page_count
    else:
        proposed_layout = None
        changes = []
        moved = 0
        archived = 0
        new_folders = 0
        summary = "No changes needed"
        after_score = before_score
        after_pages = before_pages

    return _transform_preview_payload(
        intent=intent,
        layout=layout,
        metadata=metadata,
        before_score=before_score,
        after_score=after_score,
        before_pages=before_pages,
        after_pages=after_pages,
        changes=changes,
        operations=operations,
        proposed_layout=proposed_layout,
        moved=moved,
        archived=archived,
        new_folders=new_folders,
        summary=summary,
    )


def _preview_effective_operations(layout, operations: list) -> tuple[object, list]:
    """Resolve operations one by one and keep only the ones that actually change layout."""
    from unjiggle.analyzer import preview_operations

    current_layout = layout
    effective_ops = []
    current_signature = _layout_signature(layout)

    for op in operations:
        next_layout = preview_operations(current_layout, [op])
        next_signature = _layout_signature(next_layout)
        if next_signature == current_signature:
            continue
        effective_ops.append(op)
        current_layout = next_layout
        current_signature = next_signature

    return current_layout, effective_ops


def _prepare_write(layout, operations: list) -> tuple[object, object, str | None]:
    """The raw state to write for these operations, the layout that it must read back
    as, and a problem that stops the write (None when it is safe to write).

    All operations are applied together and then cleaned up, which is what the
    preview of `json suggest` shows. The raw state is checked before the write (see
    layout_engine.check_write), so nothing is written when it would differ from that
    preview or lose an icon that no operation names.
    """
    from unjiggle import layout_engine

    return layout_engine.check_write(layout, operations)


def _build_minimal_one_page_plan(layout, metadata: dict) -> tuple[list[str], list[str]]:
    """Return (keep_visible_bundle_ids, archive_bundle_ids) for the minimal preset.

    Keeps the most important apps visible on a single physical page, in the slots
    that page 1's widgets and fixed icons leave free: a rebuild keeps those on page
    1 (analyzer.rebuilt_pages). Everything else gets archived so previews and writes
    stay truthful. The fixed icons (pinned icons, and apps with more than one icon)
    and the dock apps are in neither list (see _collect_all_apps_with_positions), so
    they stay.
    """
    from unjiggle.analyzer import first_live_index, item_slots, rebuild_room, stays_in_rebuild

    all_apps = _collect_all_apps_with_positions(layout, metadata)
    fixed = layout.fixed_ids()
    index = first_live_index(layout.pages, item_slots)
    first = [(item, item_slots(item) > 0) for item in layout.pages[index]] if index is not None else []
    max_visible = max(rebuild_room(first, lambda item: stays_in_rebuild(item, fixed), item_slots), 0)

    priority_apps = [a for a in all_apps if a["category"] in _MINIMAL_KEEP_CATS]
    keep_visible = list(dict.fromkeys(app["bundle_id"] for app in priority_apps + all_apps))[:max_visible]
    kept = set(keep_visible)
    archive_bids = [app["bundle_id"] for app in all_apps if app["bundle_id"] not in kept]

    return keep_visible, archive_bids


def _build_weighted_page_operations(layout, metadata: dict, front_cats: set[str], later_cats: set[str]) -> list:
    """move_to_page steps by category. An app that is on the home screen more than
    once does not move (it is a fixed icon, see _collect_all_apps_with_positions):
    a move takes every copy of an app and places one."""
    from unjiggle.analyzer import LayoutOperation

    all_apps = _collect_all_apps_with_positions(layout, metadata)
    operations = []
    for app in all_apps:
        cat = app["category"]
        if cat in front_cats and app["from_page"] != 1:
            operations.append(LayoutOperation(
                action="move_to_page",
                bundle_ids=[app["bundle_id"]],
                target_page=0,
            ))
        elif cat in later_cats and app["from_page"] <= 2:
            target = max(3, layout.page_count)
            operations.append(LayoutOperation(
                action="move_to_page",
                bundle_ids=[app["bundle_id"]],
                target_page=min(target - 1, len(layout.pages) - 1),
            ))
    return operations


def _build_focus_preset_operations(layout, metadata: dict) -> list:
    return _build_weighted_page_operations(layout, metadata, _FOCUS_PAGE1_CATS, _FOCUS_LATER_CATS)


def _build_relax_preset_operations(layout, metadata: dict) -> list:
    return _build_weighted_page_operations(layout, metadata, _RELAX_PAGE1_CATS, _RELAX_LATER_CATS)


def _build_minimal_preset_operations(layout, metadata: dict) -> list:
    from unjiggle.analyzer import LayoutOperation

    operations = []
    keep_visible_bids, archive_bids = _build_minimal_one_page_plan(layout, metadata)
    for bid in archive_bids:
        operations.append(LayoutOperation(
            action="move_to_app_library",
            bundle_ids=[bid],
        ))
    if keep_visible_bids:
        operations.append(LayoutOperation(
            action="compact_to_single_page",
            bundle_ids=keep_visible_bids,
        ))
    return operations


def _build_beautiful_preset_operations(layout, metadata: dict) -> list:
    from unjiggle.analyzer import LayoutOperation

    all_apps = _collect_all_apps_with_positions(layout, metadata)
    color_order = {cat: i for i, cat in enumerate(_CATEGORY_COLOR_ORDER)}
    sorted_apps = sorted(all_apps, key=lambda app: (
        color_order.get(app["category"], 99),
        app["name"],
    ))
    return [LayoutOperation(
        action="rebuild_pages",
        bundle_ids=list(dict.fromkeys(app["bundle_id"] for app in sorted_apps)),
    )]


_PRESET_BUILDERS = {
    "focus": _build_focus_preset_operations,
    "relax": _build_relax_preset_operations,
    "minimal": _build_minimal_preset_operations,
    "beautiful": _build_beautiful_preset_operations,
}


def _generate_preset_transform(preset: str, layout, metadata: dict, score) -> dict:
    """Generate a TransformPreview dict for a rule-based preset."""
    try:
        builder = _PRESET_BUILDERS[preset]
    except KeyError as exc:
        raise ValueError(f"Unknown preset: {preset}") from exc

    operations = builder(layout, metadata)
    return _resolve_transform_preview(preset, layout, metadata, score, operations)


def _generate_all_preset_transforms(layout, metadata: dict, score) -> dict[str, dict]:
    """Generate previews for every built-in preset from one shared layout snapshot."""
    return {
        preset: _generate_preset_transform(preset, layout, metadata, score)
        for preset in PRESET_CHOICES
    }


def _generate_intent_transform(
    intent: str, layout, metadata: dict, score, api_key: str, model: str | None,
) -> dict:
    """Generate a TransformPreview from the AI Stylist's operations for the user's intent.

    ``plan_warnings`` lists what the plan asked for and the preview does not do, such
    as page 1 apps that did not fit (see unjiggle.stylist.plan_warnings).
    """
    from unjiggle.stylist import plan_intent

    plan = plan_intent(intent, layout, metadata, score, api_key=api_key, model=model)
    result = _resolve_transform_preview(intent, layout, metadata, score, plan.operations)
    result["plan_warnings"] = plan.warnings
    rejected = next((w for w in plan.warnings if w["kind"] == "plan_rejected"), None)
    if rejected and not plan.operations:
        result["summary"] = rejected["message"]
    return result


@json.command(name="suggest")
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], default=None)
@click.option("--model", default=None)
@click.option(
    "--preset",
    type=click.Choice(PRESET_CHOICES, case_sensitive=False),
    default=None,
    help="Rule-based layout preset: focus, relax, minimal, beautiful. No API key needed.",
)
@click.option(
    "--intent",
    default=None,
    help="Free-text intent for LLM-powered transformation (requires API key).",
)
def json_suggest(
    api_key: str | None,
    model: str | None,
    preset: str | None,
    intent: str | None,
):
    """AI analysis with suggested operations as JSON.

    Three modes:
      --preset NAME    Rule-based transformation (no API key needed)
      --intent TEXT    LLM-powered custom transformation (API key required)
      (neither)        Rule-based archetype + observations (no API key needed),
                       or full LLM analysis if --api-key is provided
    """
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.scoring import compute_score

    if preset and intent:
        _json_err("Cannot use both --preset and --intent. Pick one.")

    if intent and not api_key:
        _json_err("--intent requires an API key. Set ANTHROPIC_API_KEY or OPENAI_API_KEY, or pass --api-key.")

    try:
        lockdown, device = connect()
    except Exception:
        _json_err("No iPhone detected")

    layout = read_layout(lockdown)
    metadata = enrich_layout(layout)
    score = compute_score(layout, metadata)

    # Mode 1: Preset-based transformation (no API key needed)
    if preset:
        try:
            result = _generate_preset_transform(preset, layout, metadata, score)
        except Exception as e:
            _json_err(f"Preset transformation failed: {e}")
        result.update(_snapshot_metadata(layout))
        _json_out(result)
        return

    # Mode 2: Intent-based LLM transformation
    if intent:
        try:
            result = _generate_intent_transform(
                intent, layout, metadata, score, api_key, model,
            )
        except Exception as e:
            _json_err(f"Intent transformation failed: {e}")
        result.update(_snapshot_metadata(layout))
        _json_out(result)
        return

    # Mode 3: No preset, no intent
    if api_key:
        # Full LLM analysis (original behavior)
        from unjiggle.analyzer import analyze as run_analysis

        try:
            result = run_analysis(layout, metadata, score, api_key=api_key, model=model)
        except Exception as e:
            _json_err(f"Analysis failed: {e}")
        _json_out(_analysis_to_json(result))
    else:
        # Rule-based fallback: archetype + observations without API key
        from unjiggle.archetypes import assign_archetype
        from unjiggle.swipetax import compute_swipe_tax

        archetype, tagline = assign_archetype(layout, metadata)
        tax = compute_swipe_tax(layout, metadata)

        payload = {
            "observations": [],
            "personality": tagline,
            "archetype": archetype,
            "score": {
                "total": round(score.total),
                "label": score.label,
            },
            "swipe_tax": _swipe_tax_to_json(tax),
        }
        payload.update(_snapshot_metadata(layout))
        _json_out(payload)


@json.command(name="presets")
def json_presets():
    """Return preview payloads for all built-in presets in one response."""
    from unjiggle.device import connect, read_layout
    from unjiggle.itunes import enrich_layout
    from unjiggle.scoring import compute_score

    try:
        lockdown, _device = connect()
    except Exception:
        _json_err("No iPhone detected")

    layout = read_layout(lockdown)
    metadata = enrich_layout(layout)
    score = compute_score(layout, metadata)

    try:
        presets = _generate_all_preset_transforms(layout, metadata, score)
    except Exception as e:
        _json_err(f"Preset generation failed: {e}")

    payload = {
        "presets": presets,
        "preset_order": list(PRESET_CHOICES),
    }
    payload.update(_snapshot_metadata(layout))
    _json_out(payload)


@json.command(name="restore")
# No exists=True: click would print usage text and exit with code 2, and a client needs
# a JSON document. The body checks the file.
@click.argument("backup_file", type=click.Path(), required=True)
def json_restore(backup_file: str):
    """Restore a previously backed up layout and verify it. Asks no question.

    The steps, in this order:
    1. Read the backup. The dates in it become dates again
       (device.restore_layout_from_file). A backup with no app on the home screen (an
       empty or damaged file, or a file that is not a backup) is refused, because it
       would take every icon off the home screen.
    2. A verified backup of the layout on the phone now (safety.verified_backup). A
       wrong restore can be undone with it: the output and the errors after the write
       have its path as "undo_backup". If the backup fails, nothing is written.
    3. The write, and the read-back check. The check passes when the phone reads back
       as the backup: the same icon state, or the same layout (the dock, the pages, the
       folders and the widgets, as the post-write check of `json apply` compares them)
       with values that SpringBoard changes on a write. It also passes when the only
       difference is apps that iOS added to the home screen at the write
       (layout_engine.ios_added_apps). The output names them in "ios_added", and the
       command does not move them. Only the backup tells which apps were on the home
       screen: the apps of the layout before the restore are not used. The restore
       often undoes an apply, and iOS can have added the same app at that apply. The
       backup does not have the app, so iOS adds it again. But when the phone reads
       back the layout that it had before the restore, the write had no effect, and the
       check fails.

    On iOS 27, an app that iOS added means that the write was not complete, so the check
    fails. The error names the apps in "ios_added". An app that is on the home screen
    and not in the backup goes to the App Library. The output names each one in
    "taken_off_home_screen", and so does the error of a failed check. A web shortcut there has "in_app_library": false, because it
    is gone. An app that the phone does not list does not stop a restore.

    A backup file does not record the device, so this command cannot refuse a backup
    of a different iPhone.
    """
    from unjiggle.device import (
        apps_taken_off,
        connect,
        parse_layout_state,
        read_layout,
        restore_layout_from_file,
        state_for_write,
        write_layout,
    )

    from unjiggle import layout_engine
    from unjiggle.safety import print_taken_off

    if not Path(backup_file).is_file():
        _json_err(f"Backup not found: {backup_file}")

    try:
        lockdown, _device = connect()
    except Exception:
        _json_err("No iPhone detected")

    try:
        raw_state = restore_layout_from_file(Path(backup_file))
        expected = parse_layout_state(raw_state)
    except Exception as e:
        _json_err(f"Failed to read backup: {e}")
    if expected.page_count == 0 or expected.total_apps == 0:
        _json_err(f"Not restored: the backup {backup_file} has no apps on the home screen. No changes made.")

    current = read_layout(lockdown)
    installed = _json_installed_apps_for_write(lockdown, current, restoring=True)
    undo_backup = _json_verified_backup(lockdown, current)
    undo = f"To undo, restore {undo_backup}."

    try:
        write_layout(lockdown, state_for_write(raw_state, installed))
        verify = read_layout(lockdown)
    except Exception as e:
        _json_err(f"Restore failed: {e}. {undo}", undo_backup=str(undo_backup))

    expected_json = _json.dumps(raw_state, default=str, sort_keys=True)
    restored_json = _json.dumps(verify.raw, default=str, sort_keys=True)
    ios_added = []
    # A failure names the apps that left the home screen too.
    taken_off = apps_taken_off(current, verify) if installed is not None else []
    gone = f" {layout_engine.describe_taken_off(taken_off, set(expected.all_bundle_ids))}" if taken_off else ""
    gone_key = {"taken_off_home_screen": taken_off} if taken_off else {}
    if expected_json != restored_json:
        # The apps of the layout before the restore are not used: see step 3 in the
        # docstring. That layout only tells when the write had no effect.
        ios_added = _read_back_check(verify, expected, before=current, apps_of_before=False)
        if ios_added is None:
            _json_err(
                f"Restore verification failed: the layout on the iPhone does not match the backup.{gone} {undo}",
                undo_backup=str(undo_backup), **gone_key,
            )
        if ios_added and installed is not None:
            _json_err(
                "Restore verification failed: iOS put apps from the App Library on the home screen."
                f" {layout_engine.describe_ios_added(ios_added, 'backup')}{gone} {undo}",
                undo_backup=str(undo_backup), ios_added=ios_added, **gone_key,
            )
        if ios_added:
            _print_ios_added(ios_added, "backup", _err_console)
        else:
            _err_console.print(
                "  The layout matches the backup. Some values of the icon state differ,"
                " because SpringBoard changes them on a write."
            )

    restored = {
        "restored": True,
        "backup": str(Path(backup_file)),
        "undo_backup": str(undo_backup),
        **_snapshot_metadata(verify),
        "result": {
            "page_count": verify.page_count,
            "total_apps": verify.total_apps,
        },
    }
    if ios_added:
        restored["ios_added"] = ios_added
    if taken_off:
        print_taken_off(taken_off, _err_console)
        restored.update(gone_key)
    _json_out(restored)


@json.command(name="render")
@click.option(
    "--card",
    type=click.Choice(("score", "mirror", "obituary", "swipetax", "transform"), case_sensitive=False),
    required=True,
)
@click.option(
    "--action",
    type=click.Choice(("preview", "clipboard", "save"), case_sensitive=False),
    default="preview",
)
@click.option("--backup", default=None, help="Backup path required for transform cards.")
@click.option("--api-key", envvar=["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], default=None)
@click.option("--model", default=None)
def json_render(card: str, action: str, backup: str | None, api_key: str | None, model: str | None):
    """Render a share card to PNG for preview, clipboard, or save."""
    import shutil

    from unjiggle.archetypes import assign_archetype
    from unjiggle.cards import (
        generate_mirror_card,
        generate_obituary_card,
        generate_swipetax_card,
        generate_transform_card,
        save_card,
    )
    from unjiggle.device import (
        connect,
        parse_layout_state,
        read_layout,
        restore_layout_from_file,
    )
    from unjiggle.itunes import enrich_layout
    from unjiggle.mirror import generate_mirror
    from unjiggle.obituary import generate_obituaries
    from unjiggle.render import copy_image, render_to_png
    from unjiggle.scoring import compute_score
    from unjiggle.swipetax import compute_swipe_tax
    from unjiggle.visualize import generate_share_card

    try:
        lockdown, _device = connect()
    except Exception:
        _json_err("No iPhone detected")

    current_layout = read_layout(lockdown)
    current_metadata = enrich_layout(current_layout)
    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    html_path = UNJIGGLE_DIR / "reports" / f"{card}-{timestamp}.html"

    if card == "score":
        score = compute_score(current_layout, current_metadata)
        archetype, personality = assign_archetype(current_layout, current_metadata)
        card_html = generate_share_card(
            current_layout,
            current_metadata,
            score,
            archetype=archetype,
            personality=personality,
        )
    elif card == "mirror":
        score = compute_score(current_layout, current_metadata)
        mirror_result = generate_mirror(
            current_layout, current_metadata, score, api_key=api_key, model=model,
        )
        card_html = generate_mirror_card(current_layout, current_metadata, mirror_result)
    elif card == "obituary":
        obituary_result = generate_obituaries(
            current_layout, current_metadata, api_key=api_key, model=model,
        )
        card_html = generate_obituary_card(current_layout, current_metadata, obituary_result)
    elif card == "swipetax":
        tax = compute_swipe_tax(current_layout, current_metadata)
        card_html = generate_swipetax_card(current_layout, current_metadata, tax)
    else:
        if not backup:
            _json_err("--backup is required for transform cards.")
        try:
            before_layout = parse_layout_state(restore_layout_from_file(Path(backup)))
        except Exception as e:
            _json_err(f"Failed to read backup: {e}")
        before_metadata = enrich_layout(before_layout)
        before_score = round(compute_score(before_layout, before_metadata).total)
        after_score = round(compute_score(current_layout, current_metadata).total)
        summary = (
            f"{before_layout.page_count} pages down to {current_layout.page_count}. "
            f"{max(before_layout.total_apps - current_layout.total_apps, 0)} apps tucked away."
        )
        merged_metadata = dict(before_metadata)
        merged_metadata.update(current_metadata)
        card_html = generate_transform_card(
            before_layout,
            current_layout,
            before_score,
            after_score,
            summary,
            merged_metadata,
        )

    save_card(card_html, html_path)
    png_path = html_path.with_suffix(".png")
    if not render_to_png(html_path, png_path):
        _json_err("PNG render failed. Install a supported Chromium browser.")

    output_path = png_path
    if action == "clipboard":
        if not copy_image(png_path):
            _json_err("Failed to copy image to clipboard.")
    elif action == "save":
        output_path = Path.home() / "Downloads" / png_path.name
        shutil.copy2(png_path, output_path)

    _json_out({
        "success": True,
        "action": action,
        "card": card,
        "html_path": str(html_path),
        "path": str(output_path),
    })


def _read_stdin() -> str:
    """All of stdin as UTF-8 text. Empty when there is no stdin."""
    stream = sys.stdin
    if stream is None:
        return ""
    data = stream.buffer.read() if hasattr(stream, "buffer") else stream.read()
    return data.decode("utf-8-sig") if isinstance(data, bytes) else data


def _operation_type_problem(op_data: dict) -> str | None:
    """What is wrong with the types of one operation of `json apply`, or None. The types
    are those of the preview's operations (the TransformOperation model of a client):
    bundle_ids is a list of texts, target_page is a whole number, and folder_name,
    old_name and gratitude are texts. Each field can also be null or missing."""
    bundle_ids = op_data.get("bundle_ids")
    if bundle_ids is not None and not (
        isinstance(bundle_ids, list) and all(isinstance(b, str) for b in bundle_ids)
    ):
        return '"bundle_ids" must be a list of bundle IDs.'
    target_page = op_data.get("target_page")
    # A JSON true or false is a bool, and a bool is also an int in Python.
    if target_page is not None and (not isinstance(target_page, int) or isinstance(target_page, bool)):
        return '"target_page" must be a whole number.'
    for key in ("folder_name", "old_name", "gratitude"):
        if op_data.get(key) is not None and not isinstance(op_data[key], str):
            return f'"{key}" must be text.'
    return None


def _read_apply_operations() -> tuple[list, str | None]:
    """The input of `json apply` from stdin: {"operations": [...], "snapshot_id": ...}.
    Returns the operations and the snapshot_id (None when the input has none). Stops the
    command with a JSON error when the input is not that."""
    try:
        data = _json.loads(_read_stdin())
    except ValueError as e:  # also a JSONDecodeError or a UnicodeDecodeError
        _json_err(f"Invalid JSON input: {e}")
    return _parse_apply_operations(data)


def _parse_apply_operations(data) -> tuple[list, str | None]:
    """Validate operations from an already decoded request (also used by checked apply)."""
    from unjiggle.analyzer import LayoutOperation

    expected = 'Expected {"operations": [...]}'
    if not isinstance(data, dict):
        _json_err(f"Invalid JSON input. {expected}")
    operations_data = data.get("operations")
    if not operations_data:
        _json_err(f"No operations provided. {expected}")
    if not isinstance(operations_data, list):
        _json_err(f"Invalid JSON input. {expected}")
    snapshot_id = data.get("snapshot_id")
    if snapshot_id is not None and not isinstance(snapshot_id, str):
        _json_err('Invalid JSON input. "snapshot_id" must be the text that the preview gave, or null.')

    ops = []
    for op_data in operations_data:
        shown = _json.dumps(op_data, ensure_ascii=False)
        if not isinstance(op_data, dict) or not isinstance(op_data.get("action"), str):
            _json_err(f'Invalid operation: {shown}. Each operation needs an "action".')
        problem = _operation_type_problem(op_data)
        if problem:
            _json_err(f"Invalid operation: {shown}. {problem}")
        ops.append(LayoutOperation(
            action=op_data["action"],
            bundle_ids=op_data.get("bundle_ids") or [],
            target_page=op_data.get("target_page"),
            folder_name=op_data.get("folder_name"),
            old_name=op_data.get("old_name"),
            gratitude=op_data.get("gratitude"),
        ))
    return ops, snapshot_id


def _json_verified_backup(lockdown, layout) -> Path:
    """safety.verified_backup() with its text on stderr. Stops the command with a JSON
    error when the backup fails, before anything is written."""
    from unjiggle import safety

    try:
        return safety.verified_backup(lockdown, layout, out=_err_console)
    except Exception as e:
        _json_err(f"Backup failed: {e}. No changes made.")


@json.command(name="check-operations")
def json_check_operations():
    """Read-only, snapshot-bound preflight of the operations used by json apply.

    A successful check certifies the engine's predicted icon-state transformation,
    not iOS rendering or the safety of a subsequent physical-device write. The
    caller must recheck the snapshot and backup immediately before any later write.
    """
    from unjiggle.device import connect, layout_parse_integrity, parse_layout_state, read_layout
    from unjiggle import layout_engine

    try:
        request = _json.loads(_read_stdin())
    except ValueError as e:
        _json_err(f"Invalid JSON input: {e}")
    ops, snapshot_id = _parse_apply_operations(request)
    include_steps = request.get("include_steps", False)
    if not isinstance(include_steps, bool):
        _json_err('"include_steps" must be true or false.')
    if include_steps and len(ops) > 50:
        _json_err("Step preflight supports at most 50 operations per request.")
    if not snapshot_id:
        _json_err('A nonempty "snapshot_id" from json scan is required for preflight.')

    try:
        lockdown, _device = connect()
    except Exception:
        _json_err("No iPhone detected")

    layout = read_layout(lockdown)
    if snapshot_id != _layout_signature(layout):
        _json_err("Not checked: the layout on the iPhone changed since the scan. Scan again.")
    integrity = layout_parse_integrity(layout)
    if not integrity["structure_preserved"] or not layout_engine.raw_state_matches(layout):
        _json_err("Not checked: the scan did not preserve the complete icon-state structure.")

    visible_ids = set(layout.all_bundle_ids)
    for op in ops:
        if op.action in ("move_to_page", "move_to_folder", "create_folder"):
            absent = [bundle_id for bundle_id in op.bundle_ids if bundle_id not in visible_ids]
            if absent:
                _json_err("Not writable: a requested app is not on the home screen.")

    _raw, predicted, problem = _prepare_write(layout, ops)
    if problem:
        _json_err(f"Not writable: {problem}.")
    if _layout_signature(predicted) == snapshot_id:
        _json_err("Not writable: the proposed operations make no change.")

    steps = []
    if include_steps:
        for index in range(1, len(ops) + 1):
            if index == len(ops):
                step_layout = predicted
            else:
                _step_raw, step_layout, step_problem = _prepare_write(layout, ops[:index])
                if step_problem:
                    _json_err(f"Not writable at step {index}: {step_problem}.")
                if _layout_signature(step_layout) == snapshot_id:
                    _json_err(f"Not writable: step {index} makes no change.")
            steps.append({"index": index, "snapshot_id": _layout_signature(step_layout),
                          "layout": _layout_summary_to_json(step_layout, {})})

    _json_out({
        "writable": True,
        "snapshot_id": snapshot_id,
        "source_raw_sha256": _raw_state_fingerprint(layout),
        "proposed_snapshot_id": _layout_signature(predicted),
        "proposed_raw_sha256": _raw_state_fingerprint(parse_layout_state(_raw)),
        "operations": [_operation_to_json(op) for op in ops],
        "proposed_layout": _layout_summary_to_json(predicted, {}),
        "steps": steps,
        "parse_integrity": integrity,
        "warning": "Engine preflight only; physical iOS placement and undo are not verified.",
    })


@json.command(name="check-library-insertion")
def json_check_library_insertion():
    """Read-only projection of one ignored User app onto a page or into a folder.

    The successful result deliberately cannot be sent to apply-checked: physical
    insertion and recovery have not been established.
    """
    from unjiggle.device import connect, layout_parse_integrity, read_installed_apps, read_layout
    from unjiggle.library_insertion import project_library_folder_insertion, project_library_insertion

    try:
        request = _json.loads(_read_stdin())
    except ValueError as error:
        _json_err(f"Invalid JSON input: {error}")
    if not isinstance(request, dict):
        _json_err("Expected a library insertion request object")
    bundle_id = request.get("bundle_id")
    target_page = request.get("target_page")
    target_folder = request.get("target_folder")
    snapshot_id = request.get("snapshot_id")
    source_hash = request.get("source_raw_sha256")
    if not isinstance(snapshot_id, str) or not snapshot_id or not isinstance(source_hash, str) or len(source_hash) != 64 or any(c not in "0123456789abcdef" for c in source_hash):
        _json_err("A current scan snapshot ID and raw-state SHA-256 are required")
    if not isinstance(bundle_id, str) or not bundle_id.strip():
        _json_err("A bundle ID is required")
    if ("target_page" in request) == ("target_folder" in request):
        _json_err("Choose exactly one existing page or folder destination")
    if "target_page" in request and (isinstance(target_page, bool) or not isinstance(target_page, int)):
        _json_err("An existing page index is required")
    if "target_folder" in request and (not isinstance(target_folder, str) or not target_folder.strip()):
        _json_err("An existing folder name is required")

    try:
        lockdown, _device = connect()
    except Exception:
        _json_err("No iPhone detected")
    source = read_layout(lockdown)
    if _layout_signature(source) != snapshot_id or _raw_state_fingerprint(source) != source_hash:
        _json_err("The source icon state changed since the scan. Scan again.")
    try:
        inventory = read_installed_apps(lockdown, source)
        if "target_folder" in request:
            proposed = project_library_folder_insertion(source, inventory, bundle_id, target_folder)
        else:
            proposed = project_library_insertion(source, inventory, bundle_id, target_page)
    except (ValueError, TypeError, KeyError) as error:
        _json_err(f"Insertion not checked: {error}")
    # Installation-proxy and SpringBoard reads are separate; refuse a result
    # if the layout drifted while the inventory request was in progress.
    if _raw_state_fingerprint(read_layout(lockdown)) != source_hash:
        _json_err("The icon state changed while reading installed apps. Scan again.")
    destination = {"target_folder": target_folder} if "target_folder" in request else {"target_page": target_page}
    _json_out({
        "writable": False,
        "bundle_id": bundle_id,
        **destination,
        "snapshot_id": snapshot_id,
        "source_raw_sha256": source_hash,
        "proposed_snapshot_id": _layout_signature(proposed),
        "proposed_raw_sha256": _raw_state_fingerprint(proposed),
        "proposed_layout": _layout_summary_to_json(proposed, {}),
        "parse_integrity": layout_parse_integrity(proposed),
        "warning": "Offline page-membership projection only; physical placement and recovery are unverified.",
    })


@json.command(name="check-library-insertions")
def json_check_library_insertions():
    """Read-only prefix projections for up to fifty App Library-only User apps."""
    from unjiggle.device import connect, layout_parse_integrity, read_installed_apps, read_layout
    from unjiggle.library_insertion import project_library_insertions

    try:
        request = _json.loads(_read_stdin())
    except ValueError as error:
        _json_err(f"Invalid JSON input: {error}")
    if not isinstance(request, dict):
        _json_err("Expected a library insertion request object")
    insertions = request.get("insertions")
    snapshot_id = request.get("snapshot_id")
    source_hash = request.get("source_raw_sha256")
    if not isinstance(snapshot_id, str) or not snapshot_id or not isinstance(source_hash, str) or len(source_hash) != 64 or any(c not in "0123456789abcdef" for c in source_hash):
        _json_err("A current scan snapshot ID and raw-state SHA-256 are required")
    if not isinstance(insertions, list) or not 1 <= len(insertions) <= 50 or any(
        not isinstance(entry, dict) or set(entry) != {"bundle_id", "target_page"}
        or not isinstance(entry["bundle_id"], str) or not entry["bundle_id"].strip()
        or isinstance(entry["target_page"], bool) or not isinstance(entry["target_page"], int)
        for entry in insertions
    ) or len({entry["bundle_id"] for entry in insertions}) != len(insertions):
        _json_err("Provide one to fifty unique bundle IDs and existing page indices")

    try:
        lockdown, _device = connect()
    except Exception:
        _json_err("No iPhone detected")
    source = read_layout(lockdown)
    if _layout_signature(source) != snapshot_id or _raw_state_fingerprint(source) != source_hash:
        _json_err("The source icon state changed since the scan. Scan again.")
    try:
        inventory = read_installed_apps(lockdown, source)
        steps = project_library_insertions(source, inventory, insertions)
    except (ValueError, TypeError, KeyError) as error:
        _json_err(f"Insertions not checked: {error}")
    if _raw_state_fingerprint(read_layout(lockdown)) != source_hash:
        _json_err("The icon state changed while reading installed apps. Scan again.")
    _json_out({
        "writable": False,
        "insertions": insertions,
        "snapshot_id": snapshot_id,
        "source_raw_sha256": source_hash,
        "proposed_snapshot_id": _layout_signature(steps[-1]),
        "proposed_raw_sha256": _raw_state_fingerprint(steps[-1]),
        "proposed_layout": _layout_summary_to_json(steps[-1], {}),
        "steps": [{"index": index, "snapshot_id": _layout_signature(step),
                   "raw_sha256": _raw_state_fingerprint(step),
                   "layout": _layout_summary_to_json(step, {})}
                  for index, step in enumerate(steps, 1)],
        "parse_integrity": layout_parse_integrity(steps[-1]),
        "warning": "Offline page-membership projections only; physical placement and recovery are unverified.",
    })


@json.command(name="check-mixed-operations")
def json_check_mixed_operations():
    """Read-only ordered projection of Home Screen moves and Library additions."""
    from unjiggle.device import connect, layout_parse_integrity, read_installed_apps, read_layout
    from unjiggle.library_insertion import project_mixed_operations

    try:
        request = _json.loads(_read_stdin())
    except ValueError as error:
        _json_err(f"Invalid JSON input: {error}")
    if not isinstance(request, dict) or set(request) != {"snapshot_id", "source_raw_sha256", "operations"}:
        _json_err("Expected a snapshot ID, raw-state SHA-256 and ordered operations")
    snapshot_id = request["snapshot_id"]
    source_hash = request["source_raw_sha256"]
    if (not isinstance(snapshot_id, str) or not snapshot_id
        or not isinstance(source_hash, str) or len(source_hash) != 64
        or any(c not in "0123456789abcdef" for c in source_hash)):
        _json_err("A current scan snapshot ID and raw-state SHA-256 are required")
    operations = request["operations"]
    if not isinstance(operations, list) or not 1 <= len(operations) <= 50:
        _json_err("Provide one to fifty ordered operations")

    try:
        lockdown, _device = connect()
    except Exception:
        _json_err("No iPhone detected")
    source = read_layout(lockdown)
    if _layout_signature(source) != snapshot_id or _raw_state_fingerprint(source) != source_hash:
        _json_err("The source icon state changed since the scan. Scan again.")
    try:
        inventory = read_installed_apps(lockdown, source)
        steps = project_mixed_operations(source, inventory, operations)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        _json_err(f"Operations not checked: {error}")
    if (_layout_signature(readback := read_layout(lockdown)) != snapshot_id
        or _raw_state_fingerprint(readback) != source_hash):
        _json_err("The icon state changed while reading installed apps. Scan again.")
    proposed = steps[-1]
    _json_out({
        "writable": False,
        "snapshot_id": snapshot_id,
        "source_raw_sha256": source_hash,
        "proposed_snapshot_id": _layout_signature(proposed),
        "proposed_raw_sha256": _raw_state_fingerprint(proposed),
        "operations": operations,
        "proposed_layout": _layout_summary_to_json(proposed, {}),
        "steps": [{"index": index, "snapshot_id": _layout_signature(step),
                   "raw_sha256": _raw_state_fingerprint(step),
                   "layout": _layout_summary_to_json(step, {})}
                  for index, step in enumerate(steps, 1)],
        "parse_integrity": layout_parse_integrity(proposed),
        "warning": "Offline projection only; physical placement, writes and recovery are unverified.",
    })


@json.command(name="apply-mixed-checked")
def json_apply_mixed_checked():
    """Experimental single checked write for an ordered mixed plan.

    Disabled independently of the library-only transport. A raw readback does
    not establish visible placement or a recoverable physical device.
    """
    from unjiggle.device import connect, read_installed_apps, read_layout
    from unjiggle.library_insertion import project_mixed_operations

    try:
        request = _json.loads(_read_stdin())
    except ValueError as error:
        _json_err(f"Invalid JSON input: {error}")
    if not isinstance(request, dict):
        _json_err("Not written: expected a checked mixed request object.")
    if (request.get("experimental_mixed_write") is not True
            or os.environ.get("UNJIGGLE_EXPERIMENTAL_MIXED_WRITE") != "1"):
        _json_err("Not written: experimental mixed Apply is disabled.")
    if set(request) != {"experimental_mixed_write", "operations", "snapshot_id",
                        "source_raw_sha256", "proposed_snapshot_id", "proposed_raw_sha256",
                        "checked_step_raw_sha256"}:
        _json_err("Not written: the checked mixed request is incomplete or has unexpected fields.")
    operations = request["operations"]
    if not isinstance(operations, list) or not 1 <= len(operations) <= 50:
        _json_err("Not written: provide one to fifty ordered operations.")
    source_id, proposed_id = request["snapshot_id"], request["proposed_snapshot_id"]
    source_hash, proposed_hash = request["source_raw_sha256"], request["proposed_raw_sha256"]
    step_hashes = request["checked_step_raw_sha256"]
    def valid_hash(value):
        return isinstance(value, str) and len(value) == 64 and all(
            character in "0123456789abcdef" for character in value)
    if (not isinstance(source_id, str) or not source_id
            or not isinstance(proposed_id, str) or not proposed_id
            or not valid_hash(source_hash) or not valid_hash(proposed_hash)
            or not isinstance(step_hashes, list) or len(step_hashes) != len(operations)
            or any(not valid_hash(value) for value in step_hashes)
            or step_hashes[-1] != proposed_hash):
        _json_err("Not written: source, proposed, and every checked step fingerprint are required.")

    try:
        lockdown, connected_device = connect()
    except Exception:
        _json_err("No iPhone detected")
    source = read_layout(lockdown)
    if _layout_signature(source) != source_id or _raw_state_fingerprint(source) != source_hash:
        _json_err("Not written: the source icon state changed since the check. Scan again.")
    try:
        inventory = read_installed_apps(lockdown, source)
        steps = project_mixed_operations(source, inventory, operations)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        _json_err(f"Not written: operations could not be verified: {error}.")
    if (_layout_signature(steps[-1]) == source_id
            or _layout_signature(steps[-1]) != proposed_id
            or [_raw_state_fingerprint(step) for step in steps] != step_hashes):
        _json_err("Not written: the checked steps do not match the proposed icon state.")
    after_inventory = read_layout(lockdown)
    if (_layout_signature(after_inventory) != source_id
            or _raw_state_fingerprint(after_inventory) != source_hash):
        _json_err("Not written: the icon state changed while reading installed apps. Scan again.")
    _json_write_checked(lockdown, connected_device, source, source_id, source_hash,
                        steps[-1].raw, proposed_id, proposed_hash, len(operations))


@json.command(name="apply-library-checked")
def json_apply_library_checked():
    """Experimental, explicitly opted-in checked insertion of one ignored User app.

    A raw readback does not certify visible icon placement or a physical undo.
    Clients must keep this path disabled until device recovery is verified.
    """
    from unjiggle.device import connect, read_installed_apps, read_layout
    from unjiggle.library_insertion import project_library_folder_insertion, project_library_insertion

    try:
        request = _json.loads(_read_stdin())
    except ValueError as error:
        _json_err(f"Invalid JSON input: {error}")
    if not isinstance(request, dict):
        _json_err("Expected a checked library insertion request object")
    # A separate environment gate prevents an ordinary checked preview from
    # becoming a device write through a mismatched or prematurely wired client.
    if (request.get("experimental_library_write") is not True
            or os.environ.get("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE") != "1"):
        _json_err("Not written: experimental library insertion is disabled.")
    bundle_id = request.get("bundle_id")
    target_page = request.get("target_page")
    target_folder = request.get("target_folder")
    if not isinstance(bundle_id, str) or not bundle_id.strip():
        _json_err("Not written: a bundle ID is required.")
    if ("target_page" in request) == ("target_folder" in request):
        _json_err("Not written: choose exactly one existing page or folder.")
    if "target_page" in request and (isinstance(target_page, bool) or not isinstance(target_page, int)):
        _json_err("Not written: an existing page index is required.")
    if "target_folder" in request and (not isinstance(target_folder, str) or not target_folder.strip()):
        _json_err("Not written: an existing folder name is required.")
    snapshot_id = request.get("snapshot_id")
    proposed_id = request.get("proposed_snapshot_id")
    source_hash = request.get("source_raw_sha256")
    proposed_hash = request.get("proposed_raw_sha256")
    if not isinstance(snapshot_id, str) or not snapshot_id or not isinstance(proposed_id, str) or not proposed_id:
        _json_err("Not written: source and proposed snapshot IDs are required.")
    if any(not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value)
           for value in (source_hash, proposed_hash)):
        _json_err("Not written: source and proposed raw-state SHA-256 values are required.")

    try:
        lockdown, connected_device = connect()
    except Exception:
        _json_err("No iPhone detected")
    source = read_layout(lockdown)
    if _layout_signature(source) != snapshot_id or _raw_state_fingerprint(source) != source_hash:
        _json_err("Not written: the source icon state changed since the check. Scan again.")
    try:
        inventory = read_installed_apps(lockdown, source)
        if "target_folder" in request:
            proposed = project_library_folder_insertion(source, inventory, bundle_id, target_folder)
        else:
            proposed = project_library_insertion(source, inventory, bundle_id, target_page)
    except (ValueError, TypeError, KeyError) as error:
        _json_err(f"Not written: insertion could not be verified: {error}.")
    predicted_id = _layout_signature(proposed)
    if (predicted_id == snapshot_id or predicted_id != proposed_id
            or _raw_state_fingerprint(proposed) != proposed_hash):
        _json_err("Not written: the checked destination does not match the proposed icon state.")
    after_inventory = read_layout(lockdown)
    if _layout_signature(after_inventory) != snapshot_id or _raw_state_fingerprint(after_inventory) != source_hash:
        _json_err("Not written: the icon state changed while reading installed apps. Scan again.")
    _json_write_checked(lockdown, connected_device, source, snapshot_id, source_hash,
                        proposed.raw, predicted_id, proposed_hash, 1)


@json.command(name="apply-library-batch-checked")
def json_apply_library_batch_checked():
    """Experimental single raw-state write for checked library insertions.

    Exact raw readback does not prove visible placement or physical recovery.
    """
    from unjiggle.device import connect, read_installed_apps, read_layout
    from unjiggle.library_insertion import project_library_insertions

    try:
        request = _json.loads(_read_stdin())
    except ValueError as error:
        _json_err(f"Invalid JSON input: {error}")
    if not isinstance(request, dict):
        _json_err("Expected a checked library batch request object")
    if (request.get("experimental_library_write") is not True
            or os.environ.get("UNJIGGLE_EXPERIMENTAL_LIBRARY_WRITE") != "1"):
        _json_err("Not written: experimental library insertion is disabled.")
    insertions = request.get("insertions")
    if not isinstance(insertions, list) or not 1 <= len(insertions) <= 50 or any(
        not isinstance(entry, dict) or set(entry) != {"bundle_id", "target_page"}
        or not isinstance(entry["bundle_id"], str) or not entry["bundle_id"].strip()
        or isinstance(entry["target_page"], bool) or not isinstance(entry["target_page"], int)
        for entry in insertions
    ) or len({entry["bundle_id"] for entry in insertions}) != len(insertions):
        _json_err("Not written: provide one to fifty unique bundle IDs and existing page indices.")
    snapshot_id = request.get("snapshot_id")
    proposed_id = request.get("proposed_snapshot_id")
    source_hash = request.get("source_raw_sha256")
    proposed_hash = request.get("proposed_raw_sha256")
    step_hashes = request.get("checked_step_raw_sha256")
    if any(not isinstance(value, str) or not value for value in (snapshot_id, proposed_id)):
        _json_err("Not written: source and proposed snapshot IDs are required.")
    def valid_hash(value):
        return isinstance(value, str) and len(value) == 64 and all(
            character in "0123456789abcdef" for character in value)
    if (not valid_hash(source_hash) or not valid_hash(proposed_hash)
            or not isinstance(step_hashes, list) or len(step_hashes) != len(insertions)
            or any(not valid_hash(value) for value in step_hashes)
            or step_hashes[-1] != proposed_hash):
        _json_err("Not written: source, proposed, and every checked step raw-state SHA-256 are required.")

    try:
        lockdown, connected_device = connect()
    except Exception:
        _json_err("No iPhone detected")
    source = read_layout(lockdown)
    if _layout_signature(source) != snapshot_id or _raw_state_fingerprint(source) != source_hash:
        _json_err("Not written: the source icon state changed since the check. Scan again.")
    try:
        inventory = read_installed_apps(lockdown, source)
        steps = project_library_insertions(source, inventory, insertions)
    except (ValueError, TypeError, KeyError) as error:
        _json_err(f"Not written: insertions could not be verified: {error}.")
    if (_layout_signature(steps[-1]) == snapshot_id
            or _layout_signature(steps[-1]) != proposed_id
            or [_raw_state_fingerprint(step) for step in steps] != step_hashes):
        _json_err("Not written: the checked steps do not match the proposed icon state.")
    after_inventory = read_layout(lockdown)
    if _layout_signature(after_inventory) != snapshot_id or _raw_state_fingerprint(after_inventory) != source_hash:
        _json_err("Not written: the icon state changed while reading installed apps. Scan again.")
    _json_write_checked(lockdown, connected_device, source, snapshot_id, source_hash,
                        steps[-1].raw, proposed_id, proposed_hash, len(insertions))


@json.command(name="apply-checked")
def json_apply_checked():
    """Apply only the exact, structure-preserving proposal previously checked.

    This command cannot guarantee SpringBoard's visible positions or restoration.
    """
    from unjiggle.device import connect, layout_parse_integrity, parse_layout_state, read_layout
    from unjiggle import layout_engine

    # The extra field binds the write to the whole destination, including
    # unchanged apps and widgets. A missing or altered identity fails before
    # connecting to the phone, creating a backup, or writing.
    try:
        request = _json.loads(_read_stdin())
    except ValueError as exc:
        _json_err(f"Invalid JSON input: {exc}")
    ops, snapshot_id = _parse_apply_operations(request)
    if not snapshot_id:
        _json_err('Checked apply requires a nonempty "snapshot_id" from the scan.')
    expected_id = request.get("proposed_snapshot_id")
    if not isinstance(expected_id, str) or not expected_id:
        _json_err('Checked apply requires a nonempty "proposed_snapshot_id" from check-operations.')
    expected_raw = request.get("source_raw_sha256")
    if not isinstance(expected_raw, str) or len(expected_raw) != 64 or any(c not in "0123456789abcdef" for c in expected_raw):
        _json_err('Checked apply requires "source_raw_sha256" from check-operations.')
    expected_destination_raw = request.get("proposed_raw_sha256")
    if not isinstance(expected_destination_raw, str) or len(expected_destination_raw) != 64 or any(c not in "0123456789abcdef" for c in expected_destination_raw):
        _json_err('Checked apply requires "proposed_raw_sha256" from check-operations.')

    try:
        lockdown, device = connect()
    except Exception:
        _json_err("No iPhone detected")
    layout = read_layout(lockdown)
    if _layout_signature(layout) != snapshot_id:
        _json_err("Not written: the iPhone layout changed since the check. Scan again.")
    if _raw_state_fingerprint(layout) != expected_raw:
        _json_err("Not written: the iPhone icon state changed since the check. Scan again.")
    integrity = layout_parse_integrity(layout)
    if not integrity["structure_preserved"] or not layout_engine.raw_state_matches(layout):
        _json_err("Not written: the scan did not preserve the complete icon-state structure.")
    visible_ids = set(layout.all_bundle_ids)
    for op in ops:
        if op.action in ("move_to_page", "move_to_folder", "create_folder"):
            if any(bundle_id not in visible_ids for bundle_id in op.bundle_ids):
                _json_err("Not written: a requested app is not on the home screen.")
    modified_raw, predicted, problem = _prepare_write(layout, ops)
    if problem:
        _json_err(f"Not written: {problem}.")
    predicted_id = _layout_signature(predicted)
    if predicted_id == snapshot_id or predicted_id != expected_id:
        _json_err("Not written: the proposed layout does not match the checked destination.")
    actual_destination_raw = _raw_state_fingerprint(parse_layout_state(modified_raw))
    if actual_destination_raw != expected_destination_raw:
        _json_err("Not written: the proposed raw icon state does not match the checked destination.")

    _json_write_checked(lockdown, device, layout, snapshot_id, expected_raw,
                        modified_raw, predicted_id, actual_destination_raw, len(ops))


def _json_write_checked(lockdown, device, layout, snapshot_id, expected_raw,
                        modified_raw, predicted_id, actual_destination_raw, requested):
    """One backup, durable recovery candidate, one write and exact raw readback."""
    from unjiggle.device import read_layout, state_for_write, write_layout

    if expected_raw == actual_destination_raw or snapshot_id == predicted_id:
        _json_err("Not written: the checked destination makes no change. No changes made.")

    device_id = _device_fingerprint(device)
    if device_id is None:
        _json_err("Not written: the connected iPhone has no reliable device identifier.")

    installed = _json_installed_apps_for_write(lockdown, layout)
    backup_path = _json_verified_backup(lockdown, layout)
    try:
        backup_sha256 = _sha256_file(backup_path)
    except Exception as exc:
        _json_err(f"Not written: verified backup could not be reopened: {exc}.", backup=str(backup_path))
    # The backup helper rereads the device, but the device can change again
    # before the actual write. Stop if either the parsed or raw state drifted.
    try:
        fresh = read_layout(lockdown)
    except Exception as exc:
        _json_err(f"Not written: the iPhone could not be reread after the backup: {exc}.",
                  backup=str(backup_path))
    if _layout_signature(fresh) != snapshot_id or _raw_state_fingerprint(fresh) != expected_raw:
        _json_err("Not written: the iPhone changed after the backup. Scan again.", backup=str(backup_path))
    # Persist a candidate recovery receipt before the write. An interrupted
    # process cannot print or save a receipt after SpringBoard accepts it.
    from unjiggle import safety

    recovery = {
        "backup": str(backup_path),
        "backup_sha256": backup_sha256,
        "source_raw_sha256": expected_raw,
        "applied_raw_sha256": actual_destination_raw,
        "applied_snapshot_id": predicted_id,
        "device_id_sha256": device_id,
    }
    try:
        journal = safety.checked_recovery_journal(backup_path, recovery)
    except Exception as exc:
        _json_err(f"Not written: checked recovery journal could not be saved: {exc}.",
                  backup=str(backup_path))
    undo = f"Backup saved at {backup_path}; review the current state before attempting recovery."
    try:
        write_layout(lockdown, state_for_write(modified_raw, installed))
        verify = read_layout(lockdown)
    except Exception as exc:
        _json_err(f"Write failed: {exc}. {undo}", backup=str(backup_path), journal=str(journal))
    # The checked contract binds the complete raw state. A matching parsed
    # page list can still hide changes to icon metadata or unsupported fields.
    # Do not issue a recovery receipt for a state other than the one written.
    if _raw_state_fingerprint(verify) != recovery["applied_raw_sha256"]:
        _json_err(f"Write verification failed: the iPhone raw icon state does not match the checked destination. {undo}",
                  backup=str(backup_path), journal=str(journal))
    result = {
        "requested": requested, "applied": requested, "backup": str(backup_path),
        "changed": True, "journal": str(journal), **_snapshot_metadata(verify),
        "verified_raw_sha256": _raw_state_fingerprint(verify),
        "result": {"page_count": verify.page_count, "total_apps": verify.total_apps},
        "recovery": recovery,
    }
    _json_out(result)


@json.command(name="pending-checked")
def json_pending_checked():
    """Show pre-write recovery candidates, including interrupted writes and restores.

    This is a disk-only read. A journal does not establish that the write
    happened; restore-checked must still verify the connected phone exactly.
    """
    from unjiggle import safety

    try:
        records = safety.checked_recovery_journals()
    except Exception as exc:
        _json_err(f"Checked recovery journals could not be read: {exc}.")
    _json_out({"records": records})


def _checked_recovery_preflight(request, label: str):
    """Read-only checks common to a recovery audit and the actual restore.

    Eligibility is momentary: restore must run these checks again immediately
    before its own verified backup and write.
    """
    from unjiggle.device import connect, layout_parse_integrity, parse_layout_state, read_layout, restore_layout_from_file
    from unjiggle import layout_engine, safety

    fields = ("backup_sha256", "source_raw_sha256", "applied_raw_sha256", "device_id_sha256")
    if not isinstance(request, dict) or any(
        not isinstance(request.get(key), str) or len(request[key]) != 64
        or any(char not in "0123456789abcdef" for char in request[key]) for key in fields
    ) or not isinstance(request.get("applied_snapshot_id"), str) or not request["applied_snapshot_id"]:
        _json_err(f"{label}: incomplete checked recovery receipt. No changes made.")
    backup_name = request.get("backup")
    if not isinstance(backup_name, str) or not backup_name or not Path(backup_name).is_file():
        _json_err(f"{label}: checked backup is missing. No changes made.")
    backup_path = Path(backup_name)
    # A receipt supplied on stdin is not authority to write. Only a matching
    # durable record in the checked backup directory can authorize recovery.
    if backup_path.parent != safety.BACKUP_DIR or backup_path.is_symlink():
        _json_err(f"{label}: checked backup is outside the recovery directory. No changes made.")
    try:
        if _sha256_file(backup_path) != request["backup_sha256"]:
            _json_err(f"{label}: checked backup changed. No changes made.")
        raw_state = restore_layout_from_file(backup_path)
        expected = parse_layout_state(raw_state)
    except Exception as exc:
        _json_err(f"{label}: checked backup could not be read: {exc}. No changes made.")
    if (expected.page_count == 0 or expected.total_apps == 0
            or not layout_parse_integrity(expected)["structure_preserved"]
            or not layout_engine.raw_state_matches(expected)
            or _raw_state_fingerprint(expected) != request["source_raw_sha256"]):
        _json_err(f"{label}: checked backup does not match a complete source layout. No changes made.")

    try:
        recorded = any(record["recovery"] == request for record in safety.checked_recovery_journals())
    except Exception as exc:
        _json_err(f"{label}: checked recovery journal could not be read: {exc}. No changes made.")
    if not recorded:
        _json_err(f"{label}: checked recovery journal does not match this receipt. No changes made.")

    try:
        lockdown, device = connect()
    except Exception:
        _json_err("No iPhone detected")
    if _device_fingerprint(device) != request["device_id_sha256"]:
        _json_err(f"{label}: a different or unidentified iPhone is connected. No changes made.")
    try:
        current = read_layout(lockdown)
    except Exception as exc:
        _json_err(f"{label}: could not read the iPhone: {exc}. No changes made.")
    if (_layout_signature(current) != request["applied_snapshot_id"]
            or _raw_state_fingerprint(current) != request["applied_raw_sha256"]):
        _json_err(f"{label}: the iPhone changed after the checked apply. No changes made.")
    return lockdown, backup_path, raw_state, current


@json.command(name="check-recovery")
def json_check_recovery():
    """Check a candidate recovery receipt against the live phone without writing.

    Takes the recovery object from pending-checked or apply-checked on stdin.
    An eligible result does not establish that SpringBoard will accept a restore.
    """
    try:
        request = _json.loads(_read_stdin())
    except ValueError as exc:
        _json_err(f"Invalid JSON input: {exc}")
    _lockdown, backup_path, _raw_state, _current = _checked_recovery_preflight(request, "Not eligible")
    _json_out({
        "eligible_for_restore_attempt": True,
        "backup": str(backup_path),
        "warning": "Read-only check only. Recheck immediately before a consented restore; physical recovery is unverified.",
    })


@json.command(name="restore-checked")
def json_restore_checked():
    """Restore an apply-checked backup only on its original unchanged device.

    Takes the exact ``recovery`` object returned by apply-checked on stdin. A
    successful in-memory check is not a guarantee of physical SpringBoard recovery.
    A failed write is never automatically retried.
    """
    from unjiggle.device import parse_layout_state, read_layout, state_for_write, write_layout

    try:
        request = _json.loads(_read_stdin())
    except ValueError as exc:
        _json_err(f"Invalid JSON input: {exc}")
    lockdown, backup_path, raw_state, current = _checked_recovery_preflight(request, "Not restored")

    installed = _json_installed_apps_for_write(lockdown, current, restoring=True)
    undo_backup = _json_verified_backup(lockdown, current)
    try:
        fresh = read_layout(lockdown)
    except Exception as exc:
        _json_err(f"Not restored: could not reread the iPhone after backup: {exc}. No changes made.", undo_backup=str(undo_backup))
    if (_layout_signature(fresh) != request["applied_snapshot_id"]
            or _raw_state_fingerprint(fresh) != request["applied_raw_sha256"]):
        _json_err("Not restored: the iPhone changed after backup. No changes made.", undo_backup=str(undo_backup))
    from unjiggle import safety

    reverse_recovery = {
        "backup": str(undo_backup),
        "backup_sha256": _sha256_file(undo_backup),
        "source_raw_sha256": request["applied_raw_sha256"],
        "applied_raw_sha256": request["source_raw_sha256"],
        "applied_snapshot_id": _layout_signature(parse_layout_state(raw_state)),
        "device_id_sha256": request["device_id_sha256"],
    }
    try:
        journal = safety.checked_recovery_journal(undo_backup, reverse_recovery, operation="restore")
    except Exception as exc:
        _json_err(f"Not restored: restore recovery journal could not be saved: {exc}. No changes made.",
                  undo_backup=str(undo_backup))
    try:
        write_layout(lockdown, state_for_write(raw_state, installed))
        verify = read_layout(lockdown)
    except Exception as exc:
        _json_err(f"Checked restore failed: {exc}. Recovery requires manual review.", undo_backup=str(undo_backup), journal=str(journal))
    # A checked restore succeeds only if the full source state returned. A
    # cosmetic-looking normalization still needs manual review on the device.
    if _raw_state_fingerprint(verify) != request["source_raw_sha256"]:
        _json_err("Checked restore verification failed: raw icon state differs. Recovery requires manual review.",
                  undo_backup=str(undo_backup), journal=str(journal))
    result = {
        "restored": True, "backup": str(backup_path), "undo_backup": str(undo_backup), "journal": str(journal),
        "restored_raw_sha256": _raw_state_fingerprint(verify),
        **_snapshot_metadata(verify),
        "result": {"page_count": verify.page_count, "total_apps": verify.total_apps},
    }
    _json_out(result)


@json.command(name="apply")
def json_apply():
    """Apply operations from JSON on stdin. Asks no question.

    The input is {"operations": [...], "snapshot_id": "..."}. snapshot_id is optional:
    the snapshot_id of the preview (json suggest or json presets). When it is there and
    the layout on the phone is not that snapshot any more, nothing is written, because
    the operations would make a layout that the owner did not see.

    The safety steps, in this order:
    1. The check of the new icon state (layout_engine.check_write): it must read back as
       the preview, lose no entry that no operation names, and add no app that is not
       on the home screen. If not, nothing is written.
    2. A verified backup (safety.verified_backup). If it fails, nothing is written.
    3. The write.
    4. The read-back check: the phone must read back as the preview. The only difference
       that it accepts is apps that iOS added to the home screen at the write, which
       were not on the home screen before it (layout_engine.ios_added_apps). The output
       names them in "ios_added", and the command does not move them. On iOS 27, such an
       app means that the write was not complete, so the check fails and the error has
       "ios_added".
    The output has the backup path, for undo with `json restore`. After a failed write or
    a failed read-back check, the error also has it.

    Neither this command nor `unjiggle suggest` performs a separate round trip
    before the requested write. The reasons:
    - Nobody can answer a question on stdin.
    - When the write path is broken, the round trip also writes to the phone, so it does
      not prevent a bad write. Step 4 checks the result and retains the backup.
      Restoring is another write and is not guaranteed to recover the layout.
    - The round trip compares the full icon state. If SpringBoard changes one value on a
      write, every apply stops.
    - It adds a write and two reads over USB, and one more reload of the home screen.
    An explicit write test uses `unjiggle safety-test --write-roundtrip` and can
    change the layout. The default safety-test command only reads and backs up.
    """
    from unjiggle import layout_engine
    from unjiggle.device import connect, read_layout, state_for_write, write_layout

    ops, snapshot_id = _read_apply_operations()

    try:
        lockdown, _device = connect()
    except Exception:
        _json_err("No iPhone detected")

    layout = read_layout(lockdown)
    if snapshot_id is not None and snapshot_id != _layout_signature(layout):
        _json_err("Not written: the layout on the iPhone changed since the preview. Make a new preview.")

    # `applied` counts the operations that change the layout, one at a time. The write
    # applies all operations together and then cleans up, as the preview of `json
    # suggest` does, so the prediction is that preview.
    _one_at_a_time, effective_ops = _preview_effective_operations(layout, ops)
    modified_raw, predicted_layout, write_problem = _prepare_write(layout, ops)
    changes = bool(effective_ops) and _layout_signature(predicted_layout) != _layout_signature(layout)
    if changes and write_problem:
        _json_err(f"Not written: {write_problem}. No changes made.")

    installed = _json_installed_apps_for_write(lockdown, layout) if changes else None

    # The backup is also made when nothing changes. Then "backup" is always the path of
    # a backup of the layout before this command, which a client can restore.
    backup_path = _json_verified_backup(lockdown, layout)

    if not changes:
        _json_out({
            "requested": len(ops),
            "applied": 0,
            "backup": str(backup_path),
            "changed": False,
            **_snapshot_metadata(layout),
            "result": {
                "page_count": layout.page_count,
                "total_apps": layout.total_apps,
            },
        })
        return

    undo = f"To undo, restore {backup_path}."
    try:
        write_layout(lockdown, state_for_write(modified_raw, installed))
        verify = read_layout(lockdown)
    except Exception as e:
        _json_err(f"Write failed: {e}. {undo}", backup=str(backup_path))
    ios_added = _read_back_check(verify, predicted_layout, before=layout)
    if ios_added is None:
        _json_err(
            f"Write verification failed: the layout on the iPhone does not match the preview. {undo}",
            backup=str(backup_path),
        )
    if ios_added and installed is not None:
        _json_err(
            "Write verification failed: iOS put apps from the App Library on the home screen."
            f" {layout_engine.describe_ios_added(ios_added, 'preview')} {undo}",
            backup=str(backup_path), ios_added=ios_added,
        )
    if ios_added:
        _print_ios_added(ios_added, "preview", _err_console)

    applied = {
        "requested": len(ops),
        "applied": len(effective_ops),
        "backup": str(backup_path),
        "changed": True,
        **_snapshot_metadata(verify),
        "result": {
            "page_count": verify.page_count,
            "total_apps": verify.total_apps,
        },
    }
    if ios_added:
        applied["ios_added"] = ios_added
    _json_out(applied)


if __name__ == "__main__":
    main()

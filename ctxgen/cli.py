from pathlib import Path
import sys

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
import typer

from ctxgen.generator import generate_rules
from ctxgen.nn_profiles import VALID_NN_TYPES, resolve_nn_profiles
from ctxgen.packer import pack_project
from ctxgen.scanner import scan_project

TARGET_FILES: dict[str, str] = {
    "agents": "AGENTS.md",
    "cursor": ".cursorrules",
    "claude": "CLAUDE.md",
    "copilot": ".github/copilot-instructions.md",
    "gemini": "GEMINI.md",
    "windsurf": ".windsurfrules",
    "cline": ".clinerules",
    "zed": ".rules",
    "prompt": "AI_INSTRUCTIONS.md",
}

TARGET_HELP_TEXT = (
    "Target format: agents, cursor, claude, copilot, gemini, windsurf, cline, zed, prompt"
)

app = typer.Typer(
    help="Generate tailored AI coding instructions and context packs for repositories.",
    add_completion=False,
)
console = Console()
err_console = Console(stderr=True)


def _run_init(
    root: Path,
    target: str,
    model: str,
    base_url: str | None,
    nn_type: str,
    redact: bool,
    no_cache: bool,
    no_gitignore: bool,
) -> None:
    """Scan repository and synthesize AI coding instructions for the selected target."""
    target_key = target.strip().lower()
    if target_key not in TARGET_FILES:
        supported = ", ".join(TARGET_FILES.keys())
        err_console.print(f"[red]Unsupported target:[/red] {target}. Supported: {supported}")
        raise typer.Exit(code=1)

    nn_key = nn_type.strip().lower()
    if nn_key not in VALID_NN_TYPES:
        err_console.print(
            f"[red]Unsupported --nn-type:[/red] {nn_type}. Supported: {', '.join(VALID_NN_TYPES)}"
        )
        raise typer.Exit(code=1)

    resolved_root = root.resolve()
    if not resolved_root.exists() or not resolved_root.is_dir():
        err_console.print(f"[red]Directory does not exist:[/red] {resolved_root}")
        raise typer.Exit(code=1)

    with console.status("[bold cyan]Scanning project structure and code patterns...[/bold cyan]"):
        scan_data = scan_project(
            resolved_root,
            use_cache=not no_cache,
            redact=redact,
            use_gitignore=not no_gitignore,
        )

    configs_count = len(scan_data.get("manifests") or scan_data.get("configs") or {})
    samples_count = len(scan_data.get("samples") or scan_data.get("sampled_files") or {})
    active_nn = resolve_nn_profiles(nn_key, scan_data.get("nn_profiles") or [])

    info_msg = (
        f"[green]✓[/green] Found [bold]{configs_count}[/bold] configs "
        f"and sampled [bold]{samples_count}[/bold] source files."
    )
    if active_nn:
        info_msg += f" NN profiles: [bold cyan]{', '.join(active_nn)}[/bold cyan]."
    if redact and scan_data.get("redacted_count"):
        info_msg += f" Redacted [bold yellow]{scan_data['redacted_count']}[/bold yellow] secret(s)."
    console.print(info_msg)

    with console.status(f"[bold cyan]Synthesizing rules using {model}...[/bold cyan]"):
        rules_text = generate_rules(
            scan_data,
            model=model,
            base_url=base_url,
            nn_type=nn_key,
        )

    out_path = resolved_root / TARGET_FILES[target_key]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(rules_text, encoding="utf-8")

    console.print(
        Panel(
            f"Saved tailored AI instructions to:\n[bold green]{out_path}[/bold green]",
            title="Done",
            border_style="green",
        )
    )


def _print_pack_stats(stats: dict, target_console: Console) -> None:
    """Print character and approximate token breakdown table."""
    title = "Context Pack Stats"
    if stats.get("max_tokens") is not None:
        title += f" (budget: {stats['max_tokens']:,} tokens)"

    table = Table(title=title, show_header=True, header_style="bold cyan")
    table.add_column("Section / File", style="white")
    table.add_column("Chars", justify="right", style="magenta")
    table.add_column("~Tokens", justify="right", style="green")

    for section_name, data in stats.get("sections", {}).items():
        table.add_row(section_name, f"{data['chars']:,}", f"~{data['tokens']:,}")

    files = stats.get("files", [])
    if files:
        table.add_section()
        for f in files:
            table.add_row(f"  {f['path']}", f"{f['chars']:,}", f"~{f['tokens']:,}")

    table.add_section()
    table.add_row(
        "[bold]Total[/bold]",
        f"[bold]{stats['total_chars']:,}[/bold]",
        f"[bold]~{stats['total_tokens']:,}[/bold]",
    )
    target_console.print(table)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    target: str = typer.Option("cursor", "--target", "-T", help=TARGET_HELP_TEXT),
    model: str = typer.Option("gemini-3.5-flash-lite", "--model", "-m", help="LLM model name"),
    base_url: str | None = typer.Option(None, "--base-url", help="OpenAI-compatible API base URL"),
    nn_type: str = typer.Option(
        "auto",
        "--nn-type",
        "--arch",
        help="NN architecture profile: auto, none, mlp, cnn, rnn, transformer, rl",
    ),
    redact: bool = typer.Option(False, "--redact", help="Mask API keys, tokens, and passwords"),
    no_cache: bool = typer.Option(False, "--no-cache", help="Disable AST symbol map cache"),
    no_gitignore: bool = typer.Option(False, "--no-gitignore", help="Ignore project .gitignore rules"),
) -> None:
    """Generate AI instruction files when invoked without a subcommand."""
    if ctx.invoked_subcommand is not None:
        return

    _run_init(
        root=Path("."),
        target=target,
        model=model,
        base_url=base_url,
        nn_type=nn_type,
        redact=redact,
        no_cache=no_cache,
        no_gitignore=no_gitignore,
    )


@app.command()
def init(
    path: Path = typer.Argument(Path("."), help="Path to target project"),
    target: str = typer.Option("cursor", "--target", "-T", help=TARGET_HELP_TEXT),
    model: str = typer.Option("gemini-3.5-flash-lite", "--model", "-m", help="LLM model name"),
    base_url: str | None = typer.Option(None, "--base-url", help="OpenAI-compatible API base URL"),
    nn_type: str = typer.Option(
        "auto",
        "--nn-type",
        "--arch",
        help="NN architecture profile: auto, none, mlp, cnn, rnn, transformer, rl",
    ),
    redact: bool = typer.Option(False, "--redact", help="Mask API keys, tokens, and passwords"),
    no_cache: bool = typer.Option(False, "--no-cache", help="Disable AST symbol map cache"),
    no_gitignore: bool = typer.Option(False, "--no-gitignore", help="Ignore project .gitignore rules"),
) -> None:
    """Generate AI instruction files for a project."""
    _run_init(
        root=path,
        target=target,
        model=model,
        base_url=base_url,
        nn_type=nn_type,
        redact=redact,
        no_cache=no_cache,
        no_gitignore=no_gitignore,
    )


@app.command()
def pack(
    path: Path = typer.Argument(Path("."), help="Path to target project"),
    task: str = typer.Option("", "--task", "-t", help="Task description to prioritize relevant files"),
    out: Path | None = typer.Option(None, "--out", "-o", help="Optional output markdown file path"),
    no_copy: bool = typer.Option(False, "--no-copy", help="Do not copy output to clipboard"),
    max_files: int = typer.Option(6, "--max-files", help="Max source files to include"),
    max_chars: int = typer.Option(4000, "--max-chars", help="Max characters per included source file"),
    max_tokens: int | None = typer.Option(None, "--max-tokens", help="Optional token budget for the whole pack"),
    strict_budget: bool = typer.Option(
        False,
        "--strict-budget",
        help="Exit with code 2 if the packed output exceeds --max-tokens (useful for CI/scripts)",
    ),
    map_only: bool = typer.Option(False, "--map-only", help="Include only project tree and API map"),
    files_only: bool = typer.Option(False, "--files-only", help="Include only relevant source files"),
    smart_compress: bool = typer.Option(
        True,
        "--smart-compress/--no-smart-compress",
        help="Use AST-based smart compression for Python files when trimming",
    ),
    no_comments: bool = typer.Option(
        False, "--no-comments", help="Strip code comments before packing to save tokens"
    ),
    remove_empty_lines: bool = typer.Option(
        False, "--remove-empty-lines", help="Remove blank lines from packed source files"
    ),
    git_diff: bool = typer.Option(False, "--git-diff", help="Pack working-tree git diff and changed files"),
    staged: bool = typer.Option(False, "--staged", help="Pack staged git diff and changed files"),
    since: str | None = typer.Option(None, "--since", help="Pack git diff since a commit/branch (e.g. HEAD~1, main)"),
    redact: bool = typer.Option(False, "--redact", help="Mask API keys, tokens, and passwords"),
    no_cache: bool = typer.Option(False, "--no-cache", help="Disable AST symbol map cache"),
    no_gitignore: bool = typer.Option(False, "--no-gitignore", help="Ignore project .gitignore rules"),
    stdout: bool = typer.Option(False, "--stdout", help="Write raw Markdown pack to stdout (for piping/scripts)"),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Suppress non-error status output"),
    stats: bool = typer.Option(False, "--stats", "-s", help="Show detailed character and token breakdown"),
) -> None:
    """Pack project tree, symbol map, git diff, and relevant source files into a single prompt."""
    if map_only and files_only:
        err_console.print("[red]Error:[/red] Cannot use --map-only and --files-only together.")
        raise typer.Exit(code=1)

    if map_only and (git_diff or staged or since is not None):
        err_console.print(
            "[red]Error:[/red] Cannot use --map-only together with --git-diff, --staged, or --since."
        )
        raise typer.Exit(code=1)

    if max_tokens is not None and max_tokens <= 0:
        err_console.print("[red]Error:[/red] --max-tokens must be greater than 0.")
        raise typer.Exit(code=1)

    if strict_budget and max_tokens is None:
        err_console.print("[red]Error:[/red] --strict-budget requires --max-tokens.")
        raise typer.Exit(code=1)

    resolved_root = path.resolve()
    if not resolved_root.exists():
        err_console.print(f"[red]Path does not exist:[/red] {resolved_root}")
        raise typer.Exit(code=1)

    should_copy = (not no_copy) and (not stdout)

    result = pack_project(
        root=resolved_root,
        task=task,
        output_file=out,
        copy_clipboard=should_copy,
        max_files=max_files,
        max_chars_per_file=max_chars,
        map_only=map_only,
        files_only=files_only,
        max_tokens=max_tokens,
        smart_compress=smart_compress,
        git_diff=git_diff,
        staged=staged,
        since=since,
        redact=redact,
        use_cache=not no_cache,
        use_gitignore=not no_gitignore,
        no_comments=no_comments,
        remove_empty_lines=remove_empty_lines,
    )

    ui_console = err_console if stdout else console

    if (git_diff or staged or since) and not result["stats"].get("git_is_repo") and not quiet:
        err_console.print("[yellow]Warning:[/yellow] Target path is not a Git repository; git diff skipped.")

    if stats and not quiet:
        _print_pack_stats(result["stats"], target_console=ui_console)

    if strict_budget and not result["within_budget"]:
        err_console.print(
            f"[red]Budget exceeded:[/red] packed ~{result['tokens']:,} tokens "
            f"(base context ~{result['base_tokens']:,} tokens), limit is {max_tokens:,}."
        )
        raise typer.Exit(code=2)

    if stdout:
        sys.stdout.write(result["text"])
        return

    if quiet:
        return

    status_msg = (
        f"[green]✓[/green] Packed [bold]{result['chars']:,}[/bold] chars "
        f"([bold cyan]~{result['tokens']:,} tokens[/bold cyan])"
    )
    if max_tokens is not None:
        status_msg += f" / budget [bold]{max_tokens:,}[/bold]"
    if redact and result["redacted_count"]:
        status_msg += f" | redacted [bold yellow]{result['redacted_count']}[/bold yellow] secret(s)"
    if result["copied"]:
        status_msg += " and copied to clipboard"
    elif not no_copy:
        status_msg += " (clipboard copy failed)"
    if result["saved_path"]:
        status_msg += f" -> [bold]{result['saved_path']}[/bold]"
    console.print(status_msg)


@app.command(name="help")
def help_cmd(
    command: str | None = typer.Argument(
        None, help="Optional command name for detailed flags (init, pack)"
    ),
) -> None:
    """Show a quick guide, common workflows, or detailed help for a specific command."""
    if command:
        cmd_name = command.strip().lower()
        if cmd_name not in {"init", "pack", "help"}:
            err_console.print(f"[red]Unknown command:[/red] {command}. Available: init, pack, help")
            raise typer.Exit(code=1)
        try:
            app(args=[cmd_name, "--help"], prog_name="ctxgen")
        except SystemExit:
            pass
        return

    console.print(
        Panel(
            "[bold cyan]ctxgen[/bold cyan] — CLI for packing repository context under strict token budgets\n"
            "and generating tailored AI coding instructions (AGENTS.md, .cursorrules, CLAUDE.md, GEMINI.md, Copilot).",
            title="ctxgen Quick Guide",
            border_style="cyan",
        )
    )

    cmd_table = Table(show_header=True, header_style="bold cyan")
    cmd_table.add_column("Command", style="bold green")
    cmd_table.add_column("Description", style="white")
    cmd_table.add_row(
        "ctxgen init [PATH]",
        "Scan project & generate AI rules (--target, --nn-type, --redact)",
    )
    cmd_table.add_row(
        "ctxgen pack [PATH]",
        "Pack tree, AST API map & relevant code (--task, --max-tokens, --git-diff, --redact)",
    )
    cmd_table.add_row(
        "ctxgen help [CMD]",
        "Show this quick guide or full flag reference for a command (e.g. ctxgen help pack)",
    )
    console.print(cmd_table)

    examples = (
        "[bold]Common Workflows:[/bold]\n"
        "  [cyan]ctxgen init . --target gemini --nn-type auto[/cyan]\n"
        "  [cyan]ctxgen pack . --task \"fix auth flow\" --max-tokens 2500 --redact --stats[/cyan]\n"
        "  [cyan]ctxgen pack . --git-diff --redact --stats[/cyan]\n"
        "  [cyan]ctxgen pack . --map-only --stdout --quiet[/cyan]\n"
        "  [cyan]ctxgen help pack[/cyan]"
    )
    console.print(Panel(examples, border_style="dim"))


if __name__ == "__main__":
    app()
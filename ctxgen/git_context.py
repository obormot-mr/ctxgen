from pathlib import Path
import subprocess


def _run_git(root: Path, args: list[str]) -> tuple[bool, str]:
    """Run a git subcommand inside root and return (success, stdout)."""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            check=False,
        )
        return proc.returncode == 0, proc.stdout
    except FileNotFoundError:
        return False, ""


def is_git_repo(root: Path) -> bool:
    """Return True if root is inside a Git work tree."""
    ok, out = _run_git(root, ["rev-parse", "--is-inside-work-tree"])
    return ok and out.strip().lower() == "true"


def get_git_context(
    root: Path,
    staged: bool = False,
    since: str | None = None,
    max_diff_chars: int = 8000,
) -> dict:
    """Return changed file paths and unified diff text for the requested Git mode."""
    if not is_git_repo(root):
        return {
            "is_repo": False,
            "changed_files": [],
            "diff_text": "",
            "mode": "none",
        }

    if since:
        name_args = ["diff", "--name-only", f"{since}...HEAD"]
        diff_args = ["diff", "--unified=3", f"{since}...HEAD"]
        mode = f"since:{since}"
    elif staged:
        name_args = ["diff", "--cached", "--name-only"]
        diff_args = ["diff", "--cached", "--unified=3"]
        mode = "staged"
    else:
        name_args = ["diff", "--name-only", "HEAD"]
        diff_args = ["diff", "--unified=3", "HEAD"]
        mode = "working-tree"

    ok_names, names_out = _run_git(root, name_args)
    ok_diff, diff_out = _run_git(root, diff_args)

    # Fallback when HEAD does not exist yet (e.g., initial repository before first commit)
    if not ok_names and not since and not staged:
        ok_names, names_out = _run_git(root, ["diff", "--name-only"])
        ok_diff, diff_out = _run_git(root, ["diff", "--unified=3"])

    changed_files: list[str] = []
    if ok_names:
        for line in names_out.splitlines():
            cleaned = line.strip().replace("\\", "/")
            if cleaned and (root / cleaned).exists():
                changed_files.append(cleaned)

    if not staged and not since:
        ok_untracked, untracked_out = _run_git(root, ["ls-files", "--others", "--exclude-standard"])
        if ok_untracked:
            for line in untracked_out.splitlines():
                cleaned = line.strip().replace("\\", "/")
                if cleaned and cleaned not in changed_files and (root / cleaned).exists():
                    changed_files.append(cleaned)

    diff_text = diff_out.strip() if ok_diff else ""
    if len(diff_text) > max_diff_chars:
        diff_text = diff_text[:max_diff_chars].rsplit("\n", 1)[0] + "\n... (diff truncated)"

    return {
        "is_repo": True,
        "changed_files": changed_files,
        "diff_text": diff_text,
        "mode": mode,
    }
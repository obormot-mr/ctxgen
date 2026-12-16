import fnmatch
import os
from pathlib import Path

from ctxgen.nn_profiles import detect_nn_profiles
from ctxgen.security import redact_secrets
from ctxgen.symbol_parser import CACHE_FILENAME, build_api_map

IGNORE_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    ".idea",
    ".vscode",
    "dist",
    "build",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "target",
    "bin",
    "obj",
}

IGNORE_FILES = {
    CACHE_FILENAME,
}

CONFIG_FILES = {
    "pyproject.toml",
    "requirements.txt",
    "setup.py",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "Makefile",
    "CMakeLists.txt",
    "Dockerfile",
    "docker-compose.yml",
    ".env.example",
}

SOURCE_EXTS = {
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".cpp",
    ".hpp",
    ".c",
    ".h",
    ".rs",
    ".go",
    ".java",
    ".cs",
}


def load_custom_ignores(root: Path) -> set[str]:
    """Load directory names, paths, and glob rules from .ctxgenignore in project root."""
    ignore_file = root / ".ctxgenignore"
    if not ignore_file.exists():
        return set()

    lines = ignore_file.read_text(encoding="utf-8", errors="ignore").splitlines()
    ignores: set[str] = set()
    for raw_line in lines:
        cleaned = raw_line.strip().replace("\\", "/").strip("/")
        if not cleaned or cleaned.startswith("#"):
            continue
        ignores.add(cleaned)
    return ignores


_load_custom_ignores = load_custom_ignores


def load_gitignore_rules(root: Path) -> list[tuple[bool, str]]:
    """Parse .gitignore rules in order as (is_negation, pattern) pairs."""
    gitignore_file = root / ".gitignore"
    if not gitignore_file.exists():
        return []

    rules: list[tuple[bool, str]] = []
    for raw_line in gitignore_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        is_negation = line.startswith("!")
        if is_negation:
            line = line[1:].strip()
        line = line.replace("\\", "/")
        if not line:
            continue
        rules.append((is_negation, line))
    return rules


def _match_ignore_rule(rel_path: Path, raw_rule: str) -> bool:
    """Check whether a relative path matches a single ignore or glob rule."""
    anchored = raw_rule.startswith("/")
    rule = raw_rule.strip("/")
    if not rule:
        return False

    rel_posix = rel_path.as_posix().strip("/")
    parts = rel_path.parts
    has_glob = any(ch in rule for ch in ("*", "?", "["))

    if anchored:
        if rel_posix == rule or rel_posix.startswith(f"{rule}/"):
            return True
        if has_glob and fnmatch.fnmatch(rel_posix, rule):
            return True
        return False

    if rule in parts:
        return True
    if rel_posix == rule or rel_posix.startswith(f"{rule}/"):
        return True
    if has_glob:
        if fnmatch.fnmatch(rel_posix, rule) or fnmatch.fnmatch(rel_path.name, rule):
            return True
        if any(fnmatch.fnmatch(part, rule) for part in parts):
            return True

    return False


def is_ignored_by_gitignore(rel_path: Path, gitignore_rules: list[tuple[bool, str]]) -> bool:
    """Evaluate effective ignore status for a path including negation (!) rules."""
    if not gitignore_rules:
        return False

    ignored = False
    for is_negation, pattern in gitignore_rules:
        if _match_ignore_rule(rel_path, pattern):
            ignored = not is_negation
    return ignored


def _has_negation_under_dir(rel_dir: Path, gitignore_rules: list[tuple[bool, str]]) -> bool:
    """Check whether .gitignore contains a negation rule targeting paths inside rel_dir."""
    prefix = rel_dir.as_posix().strip("/") + "/"
    for is_negation, pattern in gitignore_rules:
        if is_negation and pattern.lstrip("/").startswith(prefix):
            return True
    return False


def is_ignored_path(
    rel_path: Path,
    custom_ignores: set[str],
    gitignore_rules: list[tuple[bool, str]] | None = None,
) -> bool:
    """Return True if a path matches built-in ignores, .ctxgenignore, or .gitignore."""
    if rel_path.name in IGNORE_FILES:
        return True

    for rule in custom_ignores:
        if _match_ignore_rule(rel_path, rule):
            return True

    if gitignore_rules and is_ignored_by_gitignore(rel_path, gitignore_rules):
        return True

    return False


def scan_project(
    root: Path | str,
    max_sample_files: int = 8,
    max_chars_per_file: int = 3500,
    max_tree_lines: int = 200,
    use_cache: bool = True,
    redact: bool = False,
    use_gitignore: bool = True,
) -> dict:
    """Scan project tree, manifests, source samples, symbol map, and NN profiles."""
    root_path = Path(root).resolve()
    custom_ignores = load_custom_ignores(root_path)
    gitignore_rules = load_gitignore_rules(root_path) if use_gitignore else []

    tree_lines: list[str] = []
    manifests: dict[str, str] = {}
    source_files: list[Path] = []
    redacted_total = 0

    for dirpath, dirnames, filenames in os.walk(root_path):
        rel_dir = Path(dirpath).relative_to(root_path)

        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            rel_d = (rel_dir / d) if rel_dir != Path(".") else Path(d)
            custom_hit = any(_match_ignore_rule(rel_d, rule) for rule in custom_ignores)
            git_hit = (
                is_ignored_by_gitignore(rel_d, gitignore_rules)
                and not _has_negation_under_dir(rel_d, gitignore_rules)
            )

            if d in IGNORE_DIRS or d.startswith(".") or custom_hit or git_hit:
                if custom_hit:
                    indent = "  " * len(rel_dir.parts)
                    tree_lines.append(f"{indent}- {d}/ (ignored via .ctxgenignore)")
            else:
                kept_dirs.append(d)
        dirnames[:] = kept_dirs

        if rel_dir != Path("."):
            indent = "  " * (len(rel_dir.parts) - 1)
            tree_lines.append(f"{indent}- {rel_dir.name}/")

        for fname in sorted(filenames):
            if fname in IGNORE_FILES:
                continue
            fpath = Path(dirpath) / fname
            rel_file = fpath.relative_to(root_path)
            if is_ignored_path(rel_file, custom_ignores, gitignore_rules):
                continue

            indent = "  " * len(rel_dir.parts)
            tree_lines.append(f"{indent}- {fname}")

            if fname in CONFIG_FILES and len(rel_file.parts) <= 2:
                try:
                    text = fpath.read_text(encoding="utf-8", errors="ignore")[:3000]
                    if redact:
                        text, n = redact_secrets(text)
                        redacted_total += n
                    manifests[rel_file.as_posix()] = text
                except Exception:
                    pass

            if fpath.suffix.lower() in SOURCE_EXTS:
                source_files.append(fpath)

    source_files.sort(key=lambda p: (len(p.relative_to(root_path).parts), p.name))

    samples: dict[str, str] = {}
    for fpath in source_files[:max_sample_files]:
        try:
            rel_str = fpath.relative_to(root_path).as_posix()
            text = fpath.read_text(encoding="utf-8", errors="ignore")[:max_chars_per_file]
            if redact:
                text, n = redact_secrets(text)
                redacted_total += n
            samples[rel_str] = text
        except Exception:
            pass

    api_map = build_api_map(source_files, root_path, use_cache=use_cache)
    nn_profiles = detect_nn_profiles(source_files)

    return {
        "tree": "\n".join(tree_lines[:max_tree_lines]),
        "manifests": manifests,
        "configs": manifests,
        "samples": samples,
        "sampled_files": samples,
        "api_map": api_map,
        "nn_profiles": nn_profiles,
        "redacted_count": redacted_total,
    }
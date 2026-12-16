import ast
import io
import math
from pathlib import Path
import re
import subprocess
import tokenize

from ctxgen.git_context import get_git_context
from ctxgen.scanner import (
    IGNORE_DIRS,
    SOURCE_EXTS,
    is_ignored_path,
    load_custom_ignores,
    load_gitignore_rules,
    scan_project,
)
from ctxgen.security import REDACTED, redact_secrets

MIN_FILE_TOKEN_BUDGET = 80

C_STYLE_EXTS = {"c", "h", "cpp", "hpp", "java", "cs", "js", "ts", "jsx", "tsx", "go", "rs"}

TASK_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "into",
    "that",
    "this",
    "add",
    "fix",
    "make",
    "update",
    "change",
    "improve",
    "refactor",
    "optimize",
    "code",
    "file",
    "files",
    "project",
    "need",
    "want",
    "как",
    "для",
    "что",
    "чтобы",
    "нужно",
    "надо",
    "сделать",
    "улучшить",
    "исправить",
    "добавить",
    "поправить",
    "код",
    "файл",
    "проект",
}


def estimate_tokens(text: str) -> int:
    """Estimate token count without external tokenizer dependencies."""
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_chars = len(text) - ascii_chars
    return max(1, math.ceil(ascii_chars / 4.0 + non_ascii_chars / 2.0))


def _copy_to_clipboard(text: str) -> bool:
    """Copy text to the clipboard using clip on Windows with a tkinter fallback."""
    try:
        subprocess.run(["clip"], input=text.encode("utf-16le"), check=True)
        return True
    except Exception:
        pass

    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
        root.destroy()
        return True
    except Exception:
        return False


def _strip_python_comments(content: str) -> str:
    """Strip Python # comments via tokenize while preserving string literals and indentation."""
    lines = content.splitlines(keepends=True)
    comment_cols: dict[int, int] = {}

    try:
        for tok in tokenize.generate_tokens(io.StringIO(content).readline):
            if tok.type == tokenize.COMMENT:
                row = tok.start[0] - 1
                col = tok.start[1]
                # Preserve shebang on the first line
                if row == 0 and tok.string.startswith("#!"):
                    continue
                if row not in comment_cols or col < comment_cols[row]:
                    comment_cols[row] = col
    except (tokenize.TokenError, IndentationError):
        return content

    out_lines: list[str] = []
    for idx, line in enumerate(lines):
        if idx not in comment_cols:
            out_lines.append(line)
            continue
        prefix = line[: comment_cols[idx]]
        # Drop full-line comments completely
        if not prefix.strip():
            continue
        newline = "\n" if line.endswith("\n") else ""
        out_lines.append(prefix.rstrip() + newline)

    return "".join(out_lines)


def _strip_c_style_comments(content: str) -> str:
    """Strip /* ... */ and // ... comments in C-like languages without breaking URLs."""
    cleaned = re.sub(r"/\*[\s\S]*?\*/", "", content)
    out_lines: list[str] = []
    for line in cleaned.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("//"):
            continue
        # Strip trailing // comments only when not preceded by ':' (e.g. http://, https://)
        match = re.search(r"(?<!:)//.*$", line)
        if match:
            before = line[: match.start()]
            if before.count('"') % 2 == 0 and before.count("'") % 2 == 0:
                line = before.rstrip()
        out_lines.append(line)
    return "\n".join(out_lines)


def clean_source_code(
    content: str,
    ext: str,
    no_comments: bool = False,
    remove_empty_lines: bool = False,
) -> str:
    """Clean source code by stripping comments and/or blank lines before packing."""
    result = content

    if no_comments:
        if ext == "py":
            result = _strip_python_comments(result)
        elif ext in C_STYLE_EXTS:
            result = _strip_c_style_comments(result)

    if remove_empty_lines:
        result = "\n".join(line for line in result.splitlines() if line.strip())

    return result


def _truncate_at_line(text: str, max_chars: int) -> str:
    """Truncate text within max_chars without splitting mid-line when possible."""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text

    marker = "\n# ... (truncated)"
    budget = max(1, max_chars - len(marker))
    cut = text[:budget]
    if "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]
    trimmed = cut.rstrip()
    if not trimmed:
        return text[:max_chars].rstrip()
    return trimmed + marker


def _smart_compress_python(content: str, keywords: set[str], max_chars: int) -> str:
    """Compress Python source via AST, keeping imports, signatures, and task-relevant blocks."""
    if len(content) <= max_chars:
        return content

    try:
        tree = ast.parse(content)
    except SyntaxError:
        return _truncate_at_line(content, max_chars)

    lines = content.splitlines()
    chunks: list[str] = []

    for node in tree.body:
        start = getattr(node, "lineno", None)
        end = getattr(node, "end_lineno", None)
        if start is None or end is None:
            continue
        snippet = "\n".join(lines[start - 1 : end])

        if isinstance(node, (ast.Import, ast.ImportFrom)):
            chunks.append(snippet)
            continue

        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            snippet_low = snippet.lower()
            name_low = node.name.lower()
            is_relevant = bool(keywords) and any(
                kw in name_low or kw in snippet_low for kw in keywords
            )
            if is_relevant or len(snippet) <= 350:
                chunks.append(snippet)
            else:
                header_end = start
                for idx in range(start - 1, end):
                    if lines[idx].rstrip().endswith(":"):
                        header_end = idx + 1
                        break
                header = "\n".join(lines[start - 1 : header_end])
                doc = ast.get_docstring(node)
                doc_part = f'\n    """{doc.splitlines()[0]}"""' if doc else ""
                chunks.append(f"{header}{doc_part}\n    # ... (omitted)")
        else:
            if len(snippet) <= 400:
                chunks.append(snippet)
            else:
                chunks.append(_truncate_at_line(snippet, 300))

    compressed = "\n\n".join(chunks).strip()
    if not compressed:
        return _truncate_at_line(content, max_chars)
    return _truncate_at_line(compressed, max_chars)


def _prepare_content(
    content: str,
    ext: str,
    keywords: set[str],
    max_chars: int,
    smart_compress: bool,
    no_comments: bool = False,
    remove_empty_lines: bool = False,
) -> str:
    """Clean, compress, and size-cap source file content."""
    cleaned = clean_source_code(
        content,
        ext=ext,
        no_comments=no_comments,
        remove_empty_lines=remove_empty_lines,
    )
    if smart_compress and ext == "py" and len(cleaned) > max_chars:
        return _smart_compress_python(cleaned, keywords, max_chars)
    return _truncate_at_line(cleaned, max_chars)


def _fit_block_to_token_budget(
    rel_path: str,
    ext: str,
    content: str,
    keywords: set[str],
    max_chars: int,
    token_budget: int,
    smart_compress: bool,
    no_comments: bool = False,
    remove_empty_lines: bool = False,
) -> tuple[str, str] | None:
    """Fit a rendered file block within the remaining token budget."""
    if token_budget < MIN_FILE_TOKEN_BUDGET:
        return None

    approx_chars = min(max_chars, max(120, token_budget * 3))
    candidate = _prepare_content(
        content,
        ext,
        keywords,
        approx_chars,
        smart_compress,
        no_comments=no_comments,
        remove_empty_lines=remove_empty_lines,
    )
    if not candidate:
        return None

    block = f"### `{rel_path}`\n```{ext}\n{candidate}\n```"
    while estimate_tokens(block) > token_budget and len(candidate) > 120:
        approx_chars = max(120, int(len(candidate) * 0.75))
        candidate = _truncate_at_line(candidate, approx_chars)
        if not candidate:
            return None
        block = f"### `{rel_path}`\n```{ext}\n{candidate}\n```"

    if estimate_tokens(block) > token_budget:
        return None

    return candidate, block


def _extract_task_keywords(task: str) -> set[str]:
    """Extract meaningful search keywords from a task description, filtering stopwords."""
    raw_tokens = {
        tok.lower()
        for tok in re.findall(r"[A-Za-zА-Яа-яЁё_][A-Za-zА-Яа-яЁё0-9_.]*", task)
        if len(tok) >= 3
    }
    expanded: set[str] = set()
    for tok in raw_tokens:
        if tok not in TASK_STOPWORDS:
            expanded.add(tok)
        if "." in tok:
            for part in tok.split("."):
                if len(part) >= 3 and part not in TASK_STOPWORDS:
                    expanded.add(part)
    return expanded


def _extract_local_imports(path: Path, content: str, stem_to_rels: dict[str, list[str]]) -> set[str]:
    """Resolve local project files imported by the given source file."""
    imported_stems: set[str] = set()

    if path.suffix.lower() == ".py":
        try:
            tree = ast.parse(content)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imported_stems.add(alias.name.split(".")[-1].lower())
                        imported_stems.add(alias.name.split(".")[0].lower())
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported_stems.add(node.module.split(".")[-1].lower())
                    imported_stems.add(node.module.split(".")[0].lower())
        except Exception:
            pass
    elif path.suffix.lower() in {".js", ".ts", ".jsx", ".tsx"}:
        for m in re.findall(r"""(?:from|require\()\s*['"](\.[^'"]+)['"]""", content):
            imported_stems.add(Path(m).stem.lower())

    linked_rels: set[str] = set()
    for stem in imported_stems:
        for rel in stem_to_rels.get(stem, []):
            linked_rels.add(rel)
    return linked_rels


def _count_added_redactions(raw_content: str, final_content: str) -> int:
    """Count how many REDACTED markers were introduced in the final snippet."""
    return max(0, final_content.count(REDACTED) - raw_content.count(REDACTED))


def _select_relevant_files(
    root: Path,
    task: str,
    api_map: str = "",
    max_files: int = 6,
    max_chars: int = 4000,
    token_budget: int | None = None,
    smart_compress: bool = True,
    changed_files: set[str] | None = None,
    redact: bool = False,
    use_gitignore: bool = True,
    no_comments: bool = False,
    remove_empty_lines: bool = False,
) -> tuple[dict[str, str], list[str], int]:
    """Select and format source files matching a task or Git diff within budget."""
    keywords = _extract_task_keywords(task)
    api_lower = api_map.lower()
    custom_ignores = load_custom_ignores(root)
    gitignore_rules = load_gitignore_rules(root) if use_gitignore else []
    changed_set = changed_files or set()

    file_records: dict[str, dict] = {}
    stem_to_rels: dict[str, list[str]] = {}
    redacted_total = 0

    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in SOURCE_EXTS:
            continue

        rel_path = path.relative_to(root)
        rel_parts = rel_path.parts
        if any(part in IGNORE_DIRS or part.startswith(".") for part in rel_parts[:-1]):
            continue
        if is_ignored_path(rel_path, custom_ignores, gitignore_rules):
            continue

        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue

        if not content.strip():
            continue

        rel_posix = rel_path.as_posix()
        stem_lower = path.stem.lower()
        stem_to_rels.setdefault(stem_lower, []).append(rel_posix)

        score = 0
        if rel_posix in changed_set:
            score += 40

        rel_lower = rel_posix.lower()
        content_lower = content[:16000].lower()

        for kw in keywords:
            if f"{stem_lower}{path.suffix.lower()}" == kw or kw == stem_lower:
                score += 25
            elif kw in stem_lower:
                score += 12
            elif kw in rel_lower:
                score += 6

            if re.search(rf"\b{re.escape(kw)}\b", content_lower):
                score += 4
            elif kw in content_lower:
                score += 1

        if keywords:
            section_marker = f"### `{rel_posix}`".lower()
            idx = api_lower.find(section_marker)
            if idx != -1:
                section_chunk = api_lower[idx : idx + 800]
                for kw in keywords:
                    if kw in section_chunk:
                        score += 6

        file_records[rel_posix] = {
            "path": path,
            "content": content,
            "depth": len(rel_parts),
            "score": score,
        }

    if changed_set:
        seed_items = [
            (rel, rec) for rel, rec in file_records.items() if rel in changed_set
        ]
    else:
        ranked_seeds = sorted(
            (rec for rec in file_records.items() if rec[1]["score"] > 0),
            key=lambda item: (-item[1]["score"], item[1]["depth"], item[0]),
        )
        seed_items = []
        if ranked_seeds:
            top_score = ranked_seeds[0][1]["score"]
            seed_items.append(ranked_seeds[0])
            if len(ranked_seeds) > 1 and ranked_seeds[1][1]["score"] >= top_score * 0.5:
                seed_items.append(ranked_seeds[1])

    for rel_posix, rec in seed_items:
        linked = _extract_local_imports(rec["path"], rec["content"], stem_to_rels)
        for target_rel in linked:
            if target_rel != rel_posix and target_rel in file_records:
                file_records[target_rel]["score"] += 14

    candidates = [
        (rec["score"], -rec["depth"], rel_posix, rec["content"])
        for rel_posix, rec in file_records.items()
    ]
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))

    selected: dict[str, str] = {}
    rendered_blocks: list[str] = []
    has_matched = any(score > 0 for score, _, _, _ in candidates)
    remaining_tokens = token_budget

    for score, _, rel_str, raw_content in candidates[:max_files]:
        if has_matched and score == 0:
            break

        content = redact_secrets(raw_content)[0] if redact else raw_content
        ext = Path(rel_str).suffix.lstrip(".")

        if remaining_tokens is not None:
            section_overhead = 25 if not rendered_blocks else 6
            avail = remaining_tokens - section_overhead
            fitted = _fit_block_to_token_budget(
                rel_str,
                ext,
                content,
                keywords,
                max_chars,
                avail,
                smart_compress,
                no_comments=no_comments,
                remove_empty_lines=remove_empty_lines,
            )
            if fitted is None:
                break
            trimmed_content, block = fitted
            selected[rel_str] = trimmed_content
            rendered_blocks.append(block)
            remaining_tokens -= estimate_tokens(block) + section_overhead
        else:
            trimmed_content = _prepare_content(
                content,
                ext,
                keywords,
                max_chars,
                smart_compress,
                no_comments=no_comments,
                remove_empty_lines=remove_empty_lines,
            )
            selected[rel_str] = trimmed_content
            rendered_blocks.append(f"### `{rel_str}`\n```{ext}\n{trimmed_content}\n```")

        if redact:
            redacted_total += _count_added_redactions(raw_content, trimmed_content)

    if not selected and not changed_set and (token_budget is None or token_budget >= MIN_FILE_TOKEN_BUDGET):
        fallback = sorted(candidates, key=lambda item: (-item[1], item[2]))[: min(4, max_files)]
        for _, _, rel_str, raw_content in fallback:
            content = redact_secrets(raw_content)[0] if redact else raw_content
            ext = Path(rel_str).suffix.lstrip(".")

            if remaining_tokens is not None:
                section_overhead = 25 if not rendered_blocks else 6
                avail = remaining_tokens - section_overhead
                fitted = _fit_block_to_token_budget(
                    rel_str,
                    ext,
                    content,
                    keywords,
                    max_chars,
                    avail,
                    smart_compress,
                    no_comments=no_comments,
                    remove_empty_lines=remove_empty_lines,
                )
                if fitted is None:
                    break
                trimmed_content, block = fitted
                selected[rel_str] = trimmed_content
                rendered_blocks.append(block)
                remaining_tokens -= estimate_tokens(block) + section_overhead
            else:
                trimmed_content = _prepare_content(
                    content,
                    ext,
                    keywords,
                    max_chars,
                    smart_compress,
                    no_comments=no_comments,
                    remove_empty_lines=remove_empty_lines,
                )
                selected[rel_str] = trimmed_content
                rendered_blocks.append(f"### `{rel_str}`\n```{ext}\n{trimmed_content}\n```")

            if redact:
                redacted_total += _count_added_redactions(raw_content, trimmed_content)

    return selected, rendered_blocks, redacted_total


def build_context_pack_with_stats(
    root: Path | str,
    task: str = "",
    max_files: int = 6,
    max_chars_per_file: int = 4000,
    map_only: bool = False,
    files_only: bool = False,
    max_tokens: int | None = None,
    smart_compress: bool = True,
    git_diff: bool = False,
    staged: bool = False,
    since: str | None = None,
    redact: bool = False,
    use_cache: bool = True,
    use_gitignore: bool = True,
    no_comments: bool = False,
    remove_empty_lines: bool = False,
) -> tuple[str, dict]:
    """Build a Markdown context pack along with character and approximate token statistics."""
    root_path = Path(root).resolve()
    scan_data = scan_project(
        root_path,
        max_sample_files=max_files,
        max_chars_per_file=max_chars_per_file,
        use_cache=use_cache,
        redact=redact,
        use_gitignore=use_gitignore,
    )
    tree_text = scan_data.get("tree", "")
    api_map = scan_data.get("api_map") or ""
    redacted_total = 0

    use_git = git_diff or staged or bool(since)
    git_info: dict = {"is_repo": False, "changed_files": [], "diff_text": "", "mode": "none"}
    if use_git:
        git_info = get_git_context(root_path, staged=staged, since=since)

    header_parts: list[str] = ["# Task & Context Pack", f"**Project:** `{root_path.name}`"]
    if task.strip():
        header_parts.append(f"**Task:** {task.strip()}")
    if use_git and git_info["is_repo"]:
        header_parts.append(
            f"**Git Scope:** `{git_info['mode']}` ({len(git_info['changed_files'])} changed files)"
        )
    header_prefix = "\n\n".join(header_parts)

    section_stats: dict[str, dict[str, int]] = {}
    file_stats: list[dict[str, int | str]] = []
    base_parts: list[str] = [header_prefix]

    if not files_only:
        tree_block = "## Project Structure\n```text\n" + tree_text + "\n```"
        base_parts.append(tree_block)
        section_stats["Project Structure"] = {
            "chars": len(tree_block),
            "tokens": estimate_tokens(tree_block),
        }

        if api_map:
            api_block = "## Internal API Map\n" + api_map
            base_parts.append(api_block)
            section_stats["Internal API Map"] = {
                "chars": len(api_block),
                "tokens": estimate_tokens(api_block),
            }

    if use_git and git_info["diff_text"]:
        diff_text = git_info["diff_text"]
        if redact:
            diff_text, n = redact_secrets(diff_text)
            redacted_total += n
        diff_block = f"## Git Diff ({git_info['mode']})\n```diff\n{diff_text}\n```"
        base_parts.append(diff_block)
        section_stats["Git Diff"] = {
            "chars": len(diff_block),
            "tokens": estimate_tokens(diff_block),
        }

    used_base_tokens = estimate_tokens("\n\n".join(base_parts) + "\n")
    file_token_budget: int | None = None
    if max_tokens is not None:
        file_token_budget = max(0, max_tokens - used_base_tokens)

    relevant: dict[str, str] = {}
    rendered_blocks: list[str] = []
    if not map_only:
        changed_set = set(git_info["changed_files"]) if use_git else None
        relevant, rendered_blocks, n_redacted = _select_relevant_files(
            root_path,
            task=task,
            api_map=api_map,
            max_files=max_files,
            max_chars=max_chars_per_file,
            token_budget=file_token_budget,
            smart_compress=smart_compress,
            changed_files=changed_set,
            redact=redact,
            use_gitignore=use_gitignore,
            no_comments=no_comments,
            remove_empty_lines=remove_empty_lines,
        )
        redacted_total += n_redacted

    parts = list(base_parts)
    if rendered_blocks:
        files_section = "## Relevant Source Code\n" + "\n\n".join(rendered_blocks)
        parts.append(files_section)
        section_stats["Relevant Source Code"] = {
            "chars": len(files_section),
            "tokens": estimate_tokens(files_section),
        }
        for rel_path, content in relevant.items():
            file_stats.append(
                {
                    "path": rel_path,
                    "chars": len(content),
                    "tokens": estimate_tokens(content),
                }
            )

    pack_text = "\n\n".join(parts) + "\n"
    total_tokens = estimate_tokens(pack_text)
    stats = {
        "total_chars": len(pack_text),
        "total_tokens": total_tokens,
        "base_tokens": used_base_tokens,
        "max_tokens": max_tokens,
        "within_budget": True if max_tokens is None else total_tokens <= max_tokens,
        "redacted_count": redacted_total,
        "git_mode": git_info["mode"] if use_git else None,
        "git_is_repo": git_info["is_repo"] if use_git else None,
        "sections": section_stats,
        "files": file_stats,
    }
    return pack_text, stats


def build_context_pack(
    root: Path | str,
    task: str = "",
    max_files: int = 6,
    max_chars_per_file: int = 4000,
    map_only: bool = False,
    files_only: bool = False,
    max_tokens: int | None = None,
    smart_compress: bool = True,
    git_diff: bool = False,
    staged: bool = False,
    since: str | None = None,
    redact: bool = False,
    use_cache: bool = True,
    use_gitignore: bool = True,
    no_comments: bool = False,
    remove_empty_lines: bool = False,
) -> str:
    """Build a single Markdown context pack for a task or repository state."""
    pack_text, _ = build_context_pack_with_stats(
        root=root,
        task=task,
        max_files=max_files,
        max_chars_per_file=max_chars_per_file,
        map_only=map_only,
        files_only=files_only,
        max_tokens=max_tokens,
        smart_compress=smart_compress,
        git_diff=git_diff,
        staged=staged,
        since=since,
        redact=redact,
        use_cache=use_cache,
        use_gitignore=use_gitignore,
        no_comments=no_comments,
        remove_empty_lines=remove_empty_lines,
    )
    return pack_text


def pack_project(
    root: Path | str,
    task: str = "",
    output_file: Path | str | None = None,
    copy_clipboard: bool = True,
    max_files: int = 6,
    max_chars_per_file: int = 4000,
    map_only: bool = False,
    files_only: bool = False,
    max_tokens: int | None = None,
    smart_compress: bool = True,
    git_diff: bool = False,
    staged: bool = False,
    since: str | None = None,
    redact: bool = False,
    use_cache: bool = True,
    use_gitignore: bool = True,
    no_comments: bool = False,
    remove_empty_lines: bool = False,
) -> dict:
    """Build a context pack, optionally save it to disk, and copy it to the clipboard."""
    pack_text, stats = build_context_pack_with_stats(
        root=root,
        task=task,
        max_files=max_files,
        max_chars_per_file=max_chars_per_file,
        map_only=map_only,
        files_only=files_only,
        max_tokens=max_tokens,
        smart_compress=smart_compress,
        git_diff=git_diff,
        staged=staged,
        since=since,
        redact=redact,
        use_cache=use_cache,
        use_gitignore=use_gitignore,
        no_comments=no_comments,
        remove_empty_lines=remove_empty_lines,
    )

    saved_path: Path | None = None
    if output_file is not None:
        saved_path = Path(output_file).resolve()
        saved_path.parent.mkdir(parents=True, exist_ok=True)
        saved_path.write_text(pack_text, encoding="utf-8")

    copied = _copy_to_clipboard(pack_text) if copy_clipboard else False

    return {
        "text": pack_text,
        "saved_path": saved_path,
        "copied": copied,
        "chars": stats["total_chars"],
        "tokens": stats["total_tokens"],
        "base_tokens": stats["base_tokens"],
        "max_tokens": max_tokens,
        "within_budget": stats["within_budget"],
        "redacted_count": stats["redacted_count"],
        "stats": stats,
    }
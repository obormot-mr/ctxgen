import ast
import json
from pathlib import Path
import re

CACHE_FILENAME = ".ctxgen_cache.json"
CACHE_VERSION = 1

LANG_PATTERNS: dict[str, list[re.Pattern]] = {
    "cpp": [
        re.compile(r"^\s*(?:template\s*<[^>]+>\s*)?(?:class|struct|namespace)\s+\w+[^{;]*"),
        re.compile(
            r"^\s*(?:virtual\s+|static\s+|inline\s+|constexpr\s+)*[\w:<>&*\s]+\s+\w+\s*\([^;{}]*\)\s*(?:const)?\s*(?:override)?\s*(?=\{)"
        ),
    ],
    "java_cs": [
        re.compile(
            r"^\s*(?:public|private|protected|internal|abstract|sealed|static|\s)*(?:class|interface|record|enum|struct)\s+\w+[^{;]*",
        ),
        re.compile(
            r"^\s*(?:public|private|protected|internal|static|virtual|override|async|\s)+[\w<>\[\],\s]+\s+\w+\s*\([^;{}]*\)\s*(?=\{)",
        ),
    ],
    "js_ts": [
        re.compile(
            r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?(?:class|interface|type|enum)\s+\w+[^{;]*",
        ),
        re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+\w+\s*\([^)]*\)[^{;]*"),
        re.compile(
            r"^\s*(?:export\s+)?(?:const|let|var)\s+\w+\s*=\s*(?:async\s+)?\([^)]*\)\s*(?::\s*[^=]+)?=>",
        ),
    ],
    "go_rust": [
        re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:struct|enum|trait|impl|fn|func|type)\s+[^{;]+"),
    ],
}

EXT_TO_GROUP = {
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".c": "cpp",
    ".h": "cpp",
    ".java": "java_cs",
    ".cs": "java_cs",
    ".js": "js_ts",
    ".ts": "js_ts",
    ".tsx": "js_ts",
    ".jsx": "js_ts",
    ".go": "go_rust",
    ".rs": "go_rust",
}

NOISE_PREFIXES = (
    "//",
    "/*",
    "*",
    "#",
    "if ",
    "if(",
    "else",
    "for ",
    "for(",
    "while ",
    "while(",
    "switch ",
    "switch(",
    "catch ",
    "catch(",
    "return ",
    "case ",
)


def _format_arg(arg: ast.arg) -> str:
    """Format a single function parameter with optional type annotation."""
    if arg.annotation:
        try:
            return f"{arg.arg}: {ast.unparse(arg.annotation)}"
        except Exception:
            return arg.arg
    return arg.arg


def _format_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Build a readable signature string for a sync or async Python function/method."""
    args = [_format_arg(a) for a in node.args.args]
    if node.args.vararg:
        args.append(f"*{node.args.vararg.arg}")
    elif node.args.kwonlyargs:
        args.append("*")
    for kw_arg in node.args.kwonlyargs:
        args.append(_format_arg(kw_arg))
    if node.args.kwarg:
        args.append(f"**{node.args.kwarg.arg}")

    ret = ""
    if node.returns:
        try:
            ret = f" -> {ast.unparse(node.returns)}"
        except Exception:
            ret = ""

    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    return f"{prefix} {node.name}({', '.join(args)}){ret}"


def _parse_python_file(file_path: Path, root: Path) -> str | None:
    """Extract imports, functions, and classes/methods from a Python file via AST."""
    try:
        source = file_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(file_path))
    except Exception:
        return None

    rel_path = file_path.relative_to(root).as_posix()
    imports: list[str] = []
    definitions: list[str] = []

    for node in tree.body:
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            sig = _format_signature(node)
            doc = ast.get_docstring(node)
            doc_line = f'  # "{doc.splitlines()[0]}"' if doc else ""
            definitions.append(f"- `{sig}`{doc_line}")
        elif isinstance(node, ast.ClassDef):
            bases = [ast.unparse(b) for b in node.bases] if node.bases else []
            base_str = f"({', '.join(bases)})" if bases else ""
            doc = ast.get_docstring(node)
            doc_line = f'  # "{doc.splitlines()[0]}"' if doc else ""
            definitions.append(f"- `class {node.name}{base_str}`{doc_line}")
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    definitions.append(f"  - `{_format_signature(item)}`")

    if not imports and not definitions:
        return None

    lines = [f"### `{rel_path}`"]
    if imports:
        lines.append(f"Imports: `{', '.join(sorted(set(imports)))}`")
    lines.extend(definitions)
    return "\n".join(lines)


def _extract_regex_symbols(file_path: Path, root: Path, lang_group: str) -> str | None:
    """Extract class, struct, function, and type declarations for non-Python languages."""
    try:
        lines = file_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return None

    rel_path = file_path.relative_to(root).as_posix()
    patterns = LANG_PATTERNS[lang_group]
    matches: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith(NOISE_PREFIXES):
            continue
        for pat in patterns:
            if pat.match(line):
                clean_sig = re.sub(r"\s+", " ", stripped).rstrip("{").strip()
                matches.append(f"- `{clean_sig}`")
                break

    if not matches:
        return None

    return f"### `{rel_path}`\n" + "\n".join(matches[:40])


def _load_cache(root: Path) -> dict[str, dict]:
    """Load cached symbol entries from disk if version and schema match."""
    cache_path = root / CACHE_FILENAME
    if not cache_path.exists():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("version") == CACHE_VERSION and isinstance(raw.get("files"), dict):
            return raw["files"]
    except Exception:
        pass
    return {}


def _save_cache(root: Path, entries: dict[str, dict]) -> None:
    """Persist symbol cache entries to disk."""
    cache_path = root / CACHE_FILENAME
    try:
        payload = {"version": CACHE_VERSION, "files": entries}
        cache_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def build_api_map(source_files: list[Path], root: Path, use_cache: bool = True) -> str:
    """Build a symbol map of classes and functions with incremental mtime/size caching."""
    cache = _load_cache(root) if use_cache else {}
    new_cache: dict[str, dict] = {}
    sections: list[str] = []
    sorted_files = sorted(source_files, key=lambda p: (len(p.relative_to(root).parts), p.name))

    for path in sorted_files:
        rel_key = path.relative_to(root).as_posix()
        try:
            st = path.stat()
            mtime_ns = st.st_mtime_ns
            size = st.st_size
        except OSError:
            continue

        cached = cache.get(rel_key) if use_cache else None
        if cached and cached.get("mtime_ns") == mtime_ns and cached.get("size") == size:
            parsed = cached.get("parsed")
        else:
            if path.suffix == ".py":
                parsed = _parse_python_file(path, root)
            elif path.suffix in EXT_TO_GROUP:
                parsed = _extract_regex_symbols(path, root, EXT_TO_GROUP[path.suffix])
            else:
                parsed = None

        new_cache[rel_key] = {"mtime_ns": mtime_ns, "size": size, "parsed": parsed}
        if parsed:
            sections.append(parsed)

    if use_cache:
        _save_cache(root, new_cache)

    return "\n\n".join(sections)
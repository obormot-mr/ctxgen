# ctxgen

![Python](https://img.shields.io/badge/Python-3.10+-blue)
![CLI](https://img.shields.io/badge/CLI-Typer%20%2B%20Rich-007ec6)
![Pack Mode](https://img.shields.io/badge/ctxgen%20pack-100%25%20Offline-0969da)
![License](https://img.shields.io/badge/License-MIT-green)

**ctxgen** is a lightweight Python CLI utility that prepares high-signal repository context for AI coding assistants and LLMs.

It covers two core workflows:
1. **`ctxgen init`** — analyzes a repository (directory tree, manifests, AST/regex Internal API map, and neural network architectures) and generates tailored project rules for `AGENTS.md`, Cursor (`.cursorrules`), Claude (`CLAUDE.md`), Gemini (`GEMINI.md`), GitHub Copilot (`.github/copilot-instructions.md`), Windsurf (`.windsurfrules`), Cline (`.clinerules`), Zed (`.rules`), or a standalone prompt file (`AI_INSTRUCTIONS.md`) for web chats like ChatGPT or DeepSeek.
2. **`ctxgen pack`** — packs project structure, an extracted Internal API map, Git diffs, and task-relevant source files into a single Markdown prompt under a configurable token budget.

**Contents:** [Key Features](#key-features) · [Installation](#installation) · [Quick Start](#quick-start) · [Example Output](#example-output) · [Common Recipes](#common-recipes) · [Ignoring Files](#ignoring-files-gitignore--ctxgenignore) · [CLI Reference](#cli-reference) · [Project Structure](#project-structure)

---

## Key Features

- **Task-Aware Ranking & Local Import Graph:** Scores source files against `--task` keywords and automatically pulls direct local imports of the top matched modules.
- **Token Budgets & CI Guard (`--max-tokens`, `--strict-budget`):** Estimates tokens without external tokenizer dependencies, fits files cleanly within budget, and exits with code `2` in strict mode when the limit is exceeded.
- **AST-Based Smart Compression (`--smart-compress`):** For Python files exceeding the limit, preserves imports, class/function signatures, docstrings, and task-relevant blocks while collapsing unrelated bodies.
- **Code Cleanup (`--no-comments`, `--remove-empty-lines`):** Strips Python comments safely via `tokenize` (plus C/JS/TS/Java/Go/Rust comments) and blank lines to save tokens.
- **Git-Aware Context (`--git-diff`, `--staged`, `--since`):** Packs working-tree changes, staged hunks, or diffs since a commit/branch alongside changed files and their local dependencies.
- **Secret Redaction (`--redact`):** Masks PEM private keys, AWS/GitHub/OpenAI/Telegram/JWT tokens, quoted secret assignments, and `.env` secrets as `***REDACTED***`.
- **Neural Network Profiles (`--nn-type`):** Auto-detects or applies `mlp`, `cnn`, `rnn`, `transformer`, and `rl` constraints during `ctxgen init`.
- **Ignore Rules & Incremental AST Cache:** Respects `.gitignore` out of the box, supports custom `.ctxgenignore` glob rules, and caches parsed symbol maps in `.ctxgen_cache.json` by `mtime` and file size.
- **Script & Pipe Friendly (`--stdout`, `--quiet`):** Writes raw Markdown directly to `stdout` without clipboard side effects or Rich formatting.

---

## Installation

Requires **Python 3.10+**.

```powershell
git clone https://github.com/obormot-mr/ctxgen.git
cd ctxgen

python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -e .
```

### API Key Setup (only for `ctxgen init`)

Copy `.env.example` to `.env` in the repository root and set your key:

```env
OPENAI_API_KEY=your_api_key_here
# Optional: custom OpenAI-compatible base URL
OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
```

> [!NOTE]
> `ctxgen pack` runs completely offline and does not require an API key.

---

## Quick Start

```powershell
# Show quick guide and common workflows
ctxgen help
ctxgen help pack

# Generate AI coding instructions for the current repository
ctxgen init . --target agents
ctxgen init . --target cursor
ctxgen init . --target gemini --nn-type auto --redact
ctxgen init . --target cline

# Pack context focused on a specific task within a 2,000-token budget
ctxgen pack . --task "add timestamped backup naming in autofix.py" --max-tokens 2000 --redact --stats

# Pack only the project tree and Internal API map (overview mode)
ctxgen pack . --map-only --stats

# Pack uncommitted Git changes + dependent files for code review
ctxgen pack . --git-diff --redact --stats

# Pipe clean Markdown output into another tool or file
ctxgen pack . --map-only --stdout --quiet > context.md
```

---

## Example Output

```text
          Context Pack Stats (budget: 1,900 tokens)
┏━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━┳━━━━━━━━━┓
┃ Section / File       ┃ Chars ┃ ~Tokens ┃
┡━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━╇━━━━━━━━━┩
│ Project Structure    │   283 │     ~71 │
│ Internal API Map     │ 3,132 │  ~1,010 │
│ Relevant Source Code │ 2,496 │    ~682 │
├──────────────────────┼───────┼─────────┤
│   cfgcheck/autofix.py│ 1,690 │    ~451 │
│   cfgcheck/models.py │   709 │    ~207 │
├──────────────────────┼───────┼─────────┤
│ Total                │ 6,025 │  ~1,791 │
└──────────────────────┴───────┴─────────┘
✓ Packed 6,025 chars (~1,791 tokens) / budget 1,900 and copied to clipboard
```

---

## Common Recipes

```powershell
# 1. Maximum token savings (strip comments and blank lines + AST compression)
ctxgen pack . --task "refactor scanner" --max-tokens 2000 --no-comments --remove-empty-lines --stats

# 2. Review only staged changes before committing (after git add)
ctxgen pack . --staged --redact --stats

# 3. Inspect all branch changes relative to main or the last 2 commits
ctxgen pack . --since main --redact --stats
ctxgen pack . --since HEAD~2 --stats

# 4. Enforce a strict token budget in CI / scripts (exits with code 2 if exceeded)
ctxgen pack . --max-tokens 4000 --strict-budget --no-copy --quiet

# 5. Pack only relevant source files (skip tree & API map) and save to a file
ctxgen pack . --task "fix token counting" --files-only --out prompt.md --no-copy

# 6. Generate standalone prompt instructions without .gitignore filtering or AST cache
ctxgen init . --target prompt --no-gitignore --no-cache
```

---

## Ignoring Files (`.gitignore` & `.ctxgenignore`)

`ctxgen` ignores standard environment/build directories (`.git`, `.venv`, `node_modules`, `__pycache__`, `dist`, `build`, etc.) and reads `.gitignore` automatically (disable with `--no-gitignore`).

To exclude datasets, dumps, or vendored folders specifically from AI context, add a `.ctxgenignore` file to the target project root:

```gitignore
# Directories
raw_dumps/
datasets/
checkpoints/

# Glob patterns
*.npz
*.pt
*.onnx
*.log
```

> [!NOTE]
> Ignored directories appear in the generated tree as `- raw_dumps/ (ignored via .ctxgenignore)` so the AI knows they exist without spending tokens on their contents.

---

## CLI Reference

### `ctxgen init [PATH]`

| Flag | Default | Description |
| --- | --- | --- |
| `--target`, `-T` | `cursor` | Target format: `agents`, `cursor`, `claude`, `copilot`, `gemini`, `windsurf`, `cline`, `zed`, `prompt` |
| `--model`, `-m` | `gemini-3.5-flash-lite` | LLM model name |
| `--base-url` | `None` | OpenAI-compatible API base URL |
| `--nn-type`, `--arch` | `auto` | NN profile: `auto`, `none`, `mlp`, `cnn`, `rnn`, `transformer`, `rl` |
| `--redact` | `False` | Mask secrets before sending samples to the LLM |
| `--no-cache` | `False` | Disable `.ctxgen_cache.json` AST cache |
| `--no-gitignore` | `False` | Ignore project `.gitignore` rules |

### `ctxgen pack [PATH]`

| Flag | Default | Description |
| --- | --- | --- |
| `--task`, `-t` | `""` | Task description used to rank relevant files |
| `--out`, `-o` | `None` | Save Markdown pack to a file |
| `--no-copy` | `False` | Skip copying output to clipboard |
| `--max-files` | `6` | Maximum number of source files to include |
| `--max-chars` | `4000` | Maximum characters per included source file |
| `--max-tokens` | `None` | Total token budget for the whole pack |
| `--strict-budget` | `False` | Exit with code `2` if packed output exceeds `--max-tokens` |
| `--map-only` | `False` | Include only project structure and Internal API map |
| `--files-only` | `False` | Include only relevant source files |
| `--smart-compress` / `--no-smart-compress` | `True` | AST-based compression for Python files when trimming |
| `--no-comments` | `False` | Strip comments from packed source files |
| `--remove-empty-lines` | `False` | Remove blank lines from packed source files |
| `--git-diff` | `False` | Include working-tree `git diff` and prioritize changed files |
| `--staged` | `False` | Include staged `git diff --cached` and changed files |
| `--since` | `None` | Include `git diff <ref>...HEAD` (e.g. `HEAD~1`, `main`) |
| `--redact` | `False` | Mask API keys, tokens, and passwords (`***REDACTED***`) |
| `--no-cache` | `False` | Disable `.ctxgen_cache.json` AST cache |
| `--no-gitignore` | `False` | Ignore project `.gitignore` rules |
| `--stdout` | `False` | Print raw Markdown pack to `stdout` (disables clipboard) |
| `--quiet`, `-q` | `False` | Suppress non-error status output |
| `--stats`, `-s` | `False` | Print section and per-file character/token breakdown |

### `ctxgen help [COMMAND]`

Shows the quick reference guide, or detailed flag help for `init` / `pack`.

---

## Project Structure

```text
ctxgen/
├── ctxgen/
│   ├── __init__.py
│   ├── cli.py            # Typer CLI entrypoints (init, pack, help) & Rich stats
│   ├── scanner.py        # Directory tree, .gitignore/.ctxgenignore, config sampling
│   ├── symbol_parser.py  # Python AST & multi-language regex API map + incremental cache
│   ├── packer.py         # Task ranking, local import graph, token budgets, AST compression
│   ├── generator.py      # LLM rule synthesis with retry/backoff
│   ├── nn_profiles.py    # Auto-detection & prompt rules for MLP/CNN/RNN/Transformer/RL
│   ├── git_context.py    # Working-tree, staged, and --since git diff extraction
│   └── security.py       # Secret detection & redaction engine
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```
## Feedback & Contributing

This project is actively evolving, and I'd genuinely appreciate your input!

- **Found a bug or have an idea?** Open an [Issue](../../issues) — even small suggestions for the next release are welcome.
- **Want to improve the code?** Feel free to submit a Pull Request or just leave a review/critique on the current implementation.

Every bit of feedback helps make this tool better.

## Support

If this tool saved you time or helped with your workflow, you can buy me a White Monster on Patreon:

[![Patreon](https://img.shields.io/badge/Patreon-Buy%20me%20a%20Monster-F96854?style=for-the-badge&logo=patreon&logoColor=white)](https://www.patreon.com/obormot_mr)
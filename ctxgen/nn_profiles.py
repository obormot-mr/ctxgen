from pathlib import Path
import re

VALID_NN_TYPES = ("auto", "none", "mlp", "cnn", "rnn", "transformer", "rl")

NN_PROFILES: dict[str, dict[str, object]] = {
    "mlp": {
        "title": "MLP / Feedforward Networks",
        "patterns": [
            re.compile(r"\bnn\.Linear\b"),
            re.compile(r"\bDense\("),
            re.compile(r"\bMLPClassifier\b|\bMLPRegressor\b"),
        ],
        "rules": [
            "Verify exact input feature dimensions (`in_features`) and batch tensor shapes `(batch, features)` across encoder, dataset, and model layers.",
            "Keep device placement (`.to(device)`) and dtype (`torch.float32` / `torch.long`) consistent between model weights, inputs, and targets.",
            "Match loss function expectations (`MSELoss`, `BCEWithLogitsLoss`, `CrossEntropyLoss`) with raw logits vs activated outputs.",
            "Preserve checkpoint serialization format (`state_dict`, config metadata) and `model.eval()` + `torch.no_grad()` during inference.",
        ],
    },
    "cnn": {
        "title": "CNN / Convolutional Networks",
        "patterns": [
            re.compile(r"\bnn\.Conv[123]d\b"),
            re.compile(r"\bnn\.BatchNorm[123]d\b"),
            re.compile(r"\bnn\.(?:MaxPool|AvgPool|AdaptiveAvgPool)[123]d\b"),
            re.compile(r"\bConv2D\("),
        ],
        "rules": [
            "Enforce explicit spatial tensor layout `(B, C, H, W)` (or `(B, C, D, H, W)` for 3D) and channel count alignment across conv/norm/pooling blocks.",
            "Track spatial dimension changes after stride/padding/pooling and avoid hardcoded flatten sizes when `AdaptiveAvgPool2d` is safer.",
            "Keep normalization statistics and train/eval transforms consistent between training and inference pipelines.",
        ],
    },
    "rnn": {
        "title": "RNN / Sequence Models (LSTM / GRU)",
        "patterns": [
            re.compile(r"\bnn\.(?:LSTM|GRU|RNN)\b"),
            re.compile(r"\bpack_padded_sequence\b"),
            re.compile(r"\bLSTM\(|\bGRU\("),
        ],
        "rules": [
            "Enforce explicit sequence tensor layout (`batch_first=True` -> `(B, T, F)` vs `(T, B, F)`) across all recurrent layers.",
            "Handle hidden/cell states `(h_n, c_n)` cleanly across steps, detach states for truncated BPTT, and mask padded timesteps in loss computation.",
            "Apply gradient clipping (`torch.nn.utils.clip_grad_norm_`) when modifying training loops to prevent exploding gradients.",
        ],
    },
    "transformer": {
        "title": "Transformer / Attention Models",
        "patterns": [
            re.compile(r"\bnn\.MultiheadAttention\b"),
            re.compile(r"\bnn\.Transformer(?:Encoder|Decoder|EncoderLayer|DecoderLayer)?\b"),
            re.compile(r"\bscaled_dot_product_attention\b"),
            re.compile(r"\bAutoModel\b|\btransformers\b"),
        ],
        "rules": [
            "Ensure `embed_dim % num_heads == 0` and keep `batch_first=True` consistent across embeddings, attention layers, and positional encodings.",
            "Validate causal (`attn_mask`) and padding (`key_padding_mask`) mask shapes and boolean/additive conventions to prevent future-token leakage.",
            "Preserve LR warmup/decay schedulers, layer normalization placement (Pre-LN vs Post-LN), and mixed-precision (`amp`) stability.",
        ],
    },
    "rl": {
        "title": "RL / Policy-Value & Game Search Models",
        "patterns": [
            re.compile(r"\bgymnasium\b|\bimport gym\b"),
            re.compile(r"\bstable_baselines3\b"),
            re.compile(r"\bpolicy_head\b|\bvalue_head\b|\bActorCritic\b"),
            re.compile(r"\bminimax\b|\balpha_beta\b|\bmcts\b"),
        ],
        "rules": [
            "Keep value/reward scales, discount factors (`gamma`), and perspective sign conventions (e.g., side-to-move evaluation) strictly aligned between training targets and search/inference.",
            "Never mutate environment or game board state without guaranteed rollback (`push`/`pop` or copy) during search or rollouts.",
            "Separate policy/value heads, target-network sync steps, and checkpoint saving so evaluation and self-play stay reproducible.",
        ],
    },
}


def detect_nn_profiles(source_files: list[Path]) -> list[str]:
    """Detect neural network architecture profiles present across source files."""
    detected: set[str] = set()

    for fpath in source_files:
        if fpath.suffix.lower() not in {".py", ".ipynb"}:
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")[:30000]
        except Exception:
            continue

        for name, cfg in NN_PROFILES.items():
            patterns: list[re.Pattern[str]] = cfg["patterns"]  # type: ignore[assignment]
            if any(pat.search(text) for pat in patterns):
                detected.add(name)

    order = ["transformer", "cnn", "rnn", "rl", "mlp"]
    return [p for p in order if p in detected]


def resolve_nn_profiles(nn_type: str, detected: list[str]) -> list[str]:
    """Resolve active NN profile names from an explicit mode and auto-detected profiles."""
    key = nn_type.strip().lower()
    if key == "none":
        return []
    if key == "auto":
        return detected
    if key in NN_PROFILES:
        return [key]
    raise ValueError(f"Unsupported nn_type: {nn_type}. Supported: {', '.join(VALID_NN_TYPES)}")


def build_nn_prompt_block(profiles: list[str]) -> str:
    """Format prompt instructions for selected or detected NN architecture profiles."""
    if not profiles:
        return ""

    lines = ["Detected / Selected Neural Network Architecture Profiles:"]
    for prof in profiles:
        cfg = NN_PROFILES[prof]
        lines.append(f"\n### Profile: {cfg['title']} (`{prof}`)")
        for rule in cfg["rules"]:  # type: ignore[union-attr]
            lines.append(f"- {rule}")
    lines.append(
        "\nIntegrate only the architecture constraints that actually match real files/classes in this repository."
    )
    return "\n".join(lines)
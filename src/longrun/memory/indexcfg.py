"""Shared index configuration (JAG-400) — stdlib only.

One config governs BOTH stores (the per-workspace codebase index and the global
knowledge base): chunking window/overlap, ignore globs, size cap, and the optional
embedding model. Layering: DEFAULT_CONFIG <- ``config/index.yaml`` (tracked base)
<- ``data/index.overlay.yaml`` (gitignored user override).
"""
import os
import threading

from longrun.util import paths
from longrun.util.dataio import dump_yaml as _yaml_dump, load_yaml
from longrun.util.fswrite import write_text  # 62efc92644ec: atomic settings overlay

LOCK = threading.RLock()

CONFIG_PATH = os.path.join(paths.REPO_ROOT, "config", "index.yaml")
OVERLAY_PATH = os.path.join(paths.DATA_DIR, "index.overlay.yaml")

DEFAULT_CONFIG = {
    "enabled": True,
    "max_file_kb": 512,
    # JAG-415: before an agent searches a workspace, run a quick INCREMENTAL
    # re-index and make the caller WAIT for it (see codeindex.ensure_fresh). This
    # keeps the index fresh without a background "indexing…" state that would block
    # a second agent — several agents on one workspace simply serialize on the
    # build lock, and the refresh is cheap when nothing changed.
    "auto_index": True,
    # JAG-2.9: seconds between background automatic re-index passes (see
    # memory/autoidx.py). Bounded to 10..60s at runtime; the pass is INCREMENTAL and
    # a no-op when nothing changed, so the default keeps the index warm for search
    # without ever walking the tree on the request path.
    "auto_index_interval_s": 10,
    # JAG-403j: binary documents (PDF/DOCX/…) may be much larger than code files.
    "doc_max_kb": 25600,
    # JAG-490: the KNOWLEDGE base has its own size cap + ignore globs. The code
    # index still ignores *.png/*.svg/*.ipynb, but a KB folder must not.
    "knowledge_max_file_kb": 25600,
    "knowledge_ignore": [],
    # JAG-490: an online source may be a large PDF/image; cap the download.
    "url_max_kb": 51200,
    # JAG-490: OPT-IN vision caption for images whose OCR text is too thin to be
    # searchable (an OpenAI-compatible model ref, e.g. openrouter:google/gemini-2.5-flash).
    "image_caption_model": "",
    # JAG-490r2 (2027-01-01): the caption's completion budget. Measured live on a
    # real screenshot, a 400-token cap truncated the transcription mid-line — the
    # very text the surrogate exists to deliver. Tunable, never a literal in code.
    "image_caption_max_tokens": 1200,
    "image_min_chars": 80,
    # A video URL has no text to read: the WORDS are in the audio, so the source
    # is transcribed by an out-of-process transcriber. These two keys name it
    # (empty = auto-discover, see `chunk.DEFAULT_TRANSCRIBERS`); when no
    # transcriber resolves, adding the URL FAILS with the reason instead of
    # storing the page furniture. `media_transcriber_model` is a whisper size.
    "media_transcriber_python": "",
    "media_transcriber_script": "",
    "media_transcriber_model": "small",
    "media_transcriber_language": "",
    "chunk_lines": 60,
    # Hard cap per chunk in chars. 12000 chars ≈ 3000-4000 tokens worst-case
    # code — safely under the 8192-token embedder limit
    # (text-embedding-3-small), so no chunk is ever rejected by the provider
    # (live failure 2026-12-26: "maximum input length is 8192 tokens").
    "chunk_max_chars": 12000,
    "overlap_lines": 8,
    "ignore": ["*.min.js", "*.min.css", "*.map", "*.lock", "*.svg", "*.ipynb"],
    # The CODEBASE index maps the product, not its test suite: `tests/`, `spec/`,
    # `test_*.py`, `*.test.ts`… are skipped so a real symbol is not out-ranked by
    # a fixture. The knowledge base is unaffected (it indexes what you point it
    # at). Set false to index the whole tree again.
    "exclude_tests": True,
    # JAG-403j: a SHIPPED default so a fresh clone has a working embedding model
    # (not an empty field). The overlay still overrides it — set "" to force bm25-only.
    # 2026-12-14 (operator: "if to use embedding mode use a cheap model please
    # but powerful"): the shipped default was Google Gemini Embedding 001 via
    # OpenRouter ($0.025/1M tokens, 3072d). 2026-12-19 (spec D 10a): switched to
    # the CHEAPEST paid OpenRouter embedding already in the catalogue,
    # `openrouter:openai/text-embedding-3-small` ($0.02/1M, 1536d) — indexing is
    # bulk work and gets the cheap tier; pin 7fd089232442 fails if a cheaper
    # OpenRouter embedding enters the catalogue without becoming the default.
    # The old `cohere` default left every chunk unembedded (trial-key 429s fall
    # back to bm25; measured 176/176 chunks with no vector).
    "embed_model": "openrouter:openai/text-embedding-3-small",
    "embed_batch": 32,
    # J168.2.4 / P3 (2026-12-26): ONE derived index — FTS5 external-content +
    # separate `chunk_vec` + honest embed meta, rebuildable in a TEMP dir and
    # proven by `VACUUM INTO`. OFF by default (no live behaviour change).
    "single_index": False,
    "index_db": "",
    "legacy_quarantine": True,
    # JAG-403: user-added embedding models (provider/id/dim/price_per_mtok).
    "custom_models": [],
    # JAG-403: catalogue entries the user hid in the personal config.
    "disabled_models": [],
    # JAG-403b: the active research model id (``perplexity:sonar-pro`` by default).
    "research_model": "",
    "research_active": "",
    # 2026-12-18 (operator: "no hardcode … synced in real time with config files"):
    # every number the retrieval path DECIDES with is a key here, read live through
    # `load_config()` (no cache — an edit applies on the next call, no restart).
    # The Settings ▸ Knowledge card writes the same keys (core/settings.py bounds).
    "knowledge_auto_preview_chars": 2400,   # chars analysed for notebook auto-routing
    "knowledge_route_terms": 10,            # distinctive tokens of the routing decision
    "knowledge_route_min_cov": 0.5,         # coverage a notebook needs to receive a source
    "knowledge_route_min_margin": 0.15,     # lead over the runner-up notebook
    "knowledge_lex_window_mult": 5,         # lexical candidates = max(k * mult, min)
    "knowledge_lex_window_min": 30,
    "knowledge_semantic_window_mult": 3,    # semantic candidates = max(k * mult, min)
    "knowledge_semantic_window_min": 20,
    "knowledge_min_cos": 0.30,              # cosine floor to enter on semantics alone
    "knowledge_read_chars": 20000,          # read_source default chars
    "knowledge_read_max_chars": 50000,      # read_source hard cap
    "knowledge_bm25_text": 1.0,             # FTS5 bm25 weight, TEXT column
    "knowledge_bm25_name": 3.0,             # … NAME column
    "knowledge_bm25_path": 2.0,             # … PATH column
    "knowledge_tool_max_chars": 24000,      # chars the `knowledge` tool returns
    "knowledge_tool_k_max": 12,             # largest `k` the `knowledge` tool accepts
    "embed_timeout_s": 30,                  # embedding provider HTTP timeout
    "codeindex_fresh_window_s": 15,         # min age before an auto re-walk
    "autoidx_startup_delay_s": 4.0,         # delay before the background indexer starts
    "autoidx_poll_min_s": 10.0,             # poll floor while the tree keeps changing
    "autoidx_poll_max_s": 60.0,             # poll ceiling once the tree went quiet
}


def _yaml_load(text):
    """YAML (or JSON) text -> a mapping; ``{}`` on garbage (JAG-483)."""
    return load_yaml(text, default={})


def base_config():
    """DEFAULT_CONFIG merged with config/index.yaml (the tracked base)."""
    cfg = dict(DEFAULT_CONFIG)
    try:
        if os.path.isfile(CONFIG_PATH):
            with open(CONFIG_PATH, encoding="utf-8") as f:
                raw = _yaml_load(f.read())
            if isinstance(raw, dict):
                cfg.update(raw)
    except Exception:  # noqa: BLE001
        pass
    return cfg


def load_config():
    """Merged config: DEFAULT <- config/index.yaml <- data/index.overlay.yaml."""
    with LOCK:
        cfg = base_config()
        try:
            if os.path.isfile(OVERLAY_PATH):
                with open(OVERLAY_PATH, encoding="utf-8") as f:
                    raw = _yaml_load(f.read())
                if isinstance(raw, dict):
                    cfg.update(raw)
        except Exception:  # noqa: BLE001
            pass
        return cfg


def save_config(patch):
    """Persist only the keys that differ from the base, into the overlay."""
    with LOCK:
        base = base_config()
        try:
            cur = {}
            if os.path.isfile(OVERLAY_PATH):
                with open(OVERLAY_PATH, encoding="utf-8") as f:
                    cur = _yaml_load(f.read()) or {}
            if not isinstance(cur, dict):
                cur = {}
        except Exception:  # noqa: BLE001
            cur = {}
        for k, v in (patch or {}).items():
            if k in DEFAULT_CONFIG or k in base:
                if base.get(k) == v:
                    cur.pop(k, None)
                else:
                    cur[k] = v
        os.makedirs(os.path.dirname(OVERLAY_PATH), exist_ok=True)
        # 62efc92644ec: atomic (temp + os.replace). This overlay is the operator's index
        # SETTINGS delta, not a cache — a truncated in-place write makes
        # load_config fall back to the defaults, silently reverting them.
        write_text(OVERLAY_PATH, _yaml_dump(cur))
        return load_config()


def embed_model():
    """The configured embedding model ref ('' = lexical only)."""
    return str(load_config().get("embed_model") or "").strip()


def auto_index():
    """True when an agent's codebase search must refresh the index first (JAG-415).

    Defaults to True; a user can turn it off from the Codebase panel checkbox.
    """
    return bool(load_config().get("auto_index", True))


# 2026-12-18: ONE reader for the retrieval-tuning keys. `load_config()` has no cache,
# so every call sees the CURRENT file (Settings write, raw editor, watched change) —
# that is what makes "synced in real time" true. A garbage value falls back to the
# shipped default instead of raising inside a search.
def tuning(key, default=None):
    """A retrieval-tuning value, read live from the config chain."""
    v = load_config().get(key)
    return default if v is None else v


def tuning_int(key, default):
    try:
        return int(tuning(key, default))
    except (TypeError, ValueError):
        return int(default)


def tuning_float(key, default):
    try:
        return float(tuning(key, default))
    except (TypeError, ValueError):
        return float(default)

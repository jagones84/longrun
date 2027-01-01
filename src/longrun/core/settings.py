"""Schema-driven structured editors for ``config/*.yaml`` (JAG-491).

JAG-488 made the whole ``config/`` store editable from the WebUI, but only as a
raw YAML textarea. The operator asked for *objects*: a checkbox for a boolean, a
number field with its bounds, a select for an enum, a repeatable row per hook —
never hand-typed YAML.

This module is the single declaration of those forms. One schema covers the
files that have no bespoke panel (and the keys the bespoke panels do not show):

  * ``index.yaml``            chunking, size caps, knowledge knobs
  * ``compaction.yaml``       summarizer input/output caps + instruction
  * ``routing.yaml``          role patterns/models/fallbacks not owned by Subagents
  * ``decisions.yaml``        decision layer + speculative execution
  * ``hooks.yaml``            the lifecycle-hook table
  * ``mcp_clients.yaml``      env_files (clients are the MCP panel's job)

Files (or individual keys) owned by a dedicated panel are listed in
``DEDICATED`` and are DELIBERATELY absent here, so there is exactly one writer
per setting. ``tests/acceptance/f523e771060d_settings_forms.py`` walks every leaf of
every config file and fails if it is covered by neither.

JAG-499b: each section also declares its home Settings ``panel`` (harness /
hooks / tools / models / mcp / knowledge). The WebUI renders every section inside
that panel, so Settings ▸ Config — marked ``DO NOT REMOVE! ITS BACKUP`` — is no
longer needed for a normal change: everything in ``config/*.yaml`` is settable
from the panels around the Settings window.

Writes reuse the existing per-domain persistence:
  * ``index.yaml``      -> ``indexcfg.save_config`` (gitignored overlay)
  * ``compaction.yaml`` -> ``compaction_config.save`` (compaction.local.yaml)
  * ``routing.yaml``    -> ``routing.save_config`` (whole document, as before)
  * ``hooks.yaml``      -> ``data/hooks.overlay.yaml`` (base file keeps its docs)
  * ``decisions.yaml``  -> ``data/decisions.overlay.yaml``
  * ``mcp_clients.yaml``-> ``config/mcp_clients.local.json`` (gitignored)
No base file is rewritten, so the commented shipped config stays intact.
"""
import os

from longrun.util import dataio
from longrun.util import paths

CONFIG_DIR = os.path.join(paths.REPO_ROOT, "config")
HOOKS_OVERLAY = os.path.join(paths.DATA_DIR, "hooks.overlay.yaml")
DECISIONS_OVERLAY = os.path.join(paths.DATA_DIR, "decisions.overlay.yaml")
TRACE_OVERLAY = os.path.join(paths.DATA_DIR, "trace_policy.overlay.yaml")
JOBS_OVERLAY = os.path.join(paths.DATA_DIR, "jobs.overlay.yaml")
RERANK_OVERLAY = os.path.join(paths.DATA_DIR, "rerank.overlay.yaml")
# the voice overlay path is OWNED by `voice.STT_OVERLAY_PATH` (one writer, one path)
# 2026-12-30: every sibling overlay goes through ONE resolver — a test's
# LONGRUN_CONFIG_OVERLAY_DIR moves them all out of the operator's checkout.
SCHEDULER_OVERLAY = paths.config_overlay_path(CONFIG_DIR, "scheduler.local.yaml")
DEVICES_OVERLAY = paths.config_overlay_path(CONFIG_DIR, "devices.local.yaml")
EDITOR_OVERLAY = paths.config_overlay_path(CONFIG_DIR, "editor_context.local.yaml")
MARKET_OVERLAY = paths.config_overlay_path(CONFIG_DIR, "market.local.yaml")
IMAGE_OVERLAY = os.path.join(paths.DATA_DIR, "images.overlay.yaml")
# ONE derivation, in docreview (the reader): a second expression here would
# let a save land where the checker never looks.
DOCS_OVERLAY = None  # resolved lazily via docreview.docs_overlay_path
TAXONOMY_OVERLAY = paths.config_overlay_path(CONFIG_DIR, "market_taxonomy.local.yaml")


def _f(path, label, type_="text", **kw):
    """One field descriptor. `path` is dotted inside the effective document."""
    out = {"path": path, "label": label, "type": type_}
    out.update(kw)
    return out


# 2026-12-12: compact constructors for the long tables below. They exist so a card
# of forty leaves stays reviewable and every bound is one token away on its line.
def _i(path, label, lo=None, hi=None, help=""):
    kw = {}
    if lo is not None:
        kw["min"] = lo
    if hi is not None:
        kw["max"] = hi
    if help:
        kw["help"] = help
    return _f(path, label, "int", **kw)


def _fl(path, label, lo=None, hi=None, help=""):
    kw = {}
    if lo is not None:
        kw["min"] = lo
    if hi is not None:
        kw["max"] = hi
    if help:
        kw["help"] = help
    return _f(path, label, "float", **kw)


def _b(path, label, help=""):
    return _f(path, label, "bool", **({"help": help} if help else {}))


def _t(path, label, help=""):
    return _f(path, label, "text", **({"help": help} if help else {}))


def _sl(path, label, help=""):
    return _f(path, label, "strlist", **({"help": help} if help else {}))


# --------------------------------------------------------------- sections ----
SECTIONS = [
    {
        "file": "index.yaml", "id": "index", "panel": "knowledge",
        "title": "Indexing & knowledge",
        "help": ("How the codebase index and the knowledge base cut, cap and "
                 "skip content. The embedding MODEL itself lives in Models."),
        "fields": [
            _f("enabled", "indexing enabled", "bool"),
            # 2027-01-01: the vision caption budget (index.yaml). Measured: a 400-token
            # literal truncated transcripts a blind session depends on.
            _i("image_caption_max_tokens", "vision caption budget (tokens)", 64, 8192,
               "Tokens a machine caption of an attached image may use."),
            # 2026-12-16: the "rebuild automatically" checkbox edited `automatic`, a key
            # NOTHING reads — the code reads `auto_index` (indexcfg.auto_index), owned by
            # the right-rail Codebase toggle (DEDICATED ▸ "right rail ▸ Codebase"). The
            # knob was a decoy: toggling it changed no behaviour while the index sat
            # 2h stale. It is removed rather than aliased: ONE writer per value.
            _f("max_file_kb", "code · file cap (KB)", "int", min=1, max=1048576,
               help="The largest file the CODE index reads."),
            _f("doc_max_kb", "documents · text cap (KB)", "int",
               min=1, max=1048576,
               help="The largest PDF / DOCX / PPTX / ODT, measured as its "
                    "extracted text."),
            _f("chunk_lines", "chunk size (lines)", "int", min=5, max=2000),
            _f("chunk_max_chars", "chunk cap (chars)", "int", min=500, max=100000,
               help="Hard cap per chunk. 12000 chars ≈ 3000-4000 tokens, safely "
                    "under the 8192-token embedder limit; oversize bodies/lines split."),
            _f("overlap_lines", "chunk overlap (lines)", "int", min=0, max=500),
            _f("ignore", "code · ignore globs", "strlist",
               help="One glob per line. Applies to the CODE index only."),
            _f("exclude_tests", "code · skip tests", "bool",
               help="Leave the test tree out of the CODE index (tests/, spec/, "
                    "test_*.py, *.test.ts…). The knowledge base is unaffected."),
            # 94d1bdc3d0b0: one label per line — the long ones ("documents · extracted
            # text cap (KB)") wrapped onto a second line inside their column and
            # the row tops no longer lined up; the size caps now pair two per row
            # and every label fits its column.
            _f("knowledge_max_file_kb", "knowledge · file cap (KB)", "int",
               min=1, max=1048576),
            _f("url_max_kb", "download cap (KB)", "int", min=1, max=1048576,
               help="A URL fetched for the knowledge base is truncated at this "
                    "size."),
            _f("knowledge_ignore", "knowledge · ignore globs", "strlist",
               help="One glob per line. Empty = index every supported file."),
            _f("image_caption_model", "image caption model", "text", wide=True,
               placeholder="openrouter:google/gemini-2.5-flash",
               help="Empty = OCR only. A vision model ref captions images with "
                    "too little text to be searchable."),
            _f("image_min_chars", "image · min OCR chars", "int", min=0, max=5000,
               help="Images with fewer OCR chars than this go to the caption "
                    "model instead."),
            _f("media_transcriber_python", "video · transcriber python", "text",
               placeholder="~/mcp/yt-whisper/venv/bin/python",
               help="Interpreter of the transcriber that turns a video URL into "
                    "text. Empty = auto-discover."),
            _f("media_transcriber_script", "video · transcriber script", "text",
               placeholder="~/mcp/yt-whisper/transcribe.py",
               help="Script run as `<python> <script> <url> --output_text …`. "
                    "Empty = auto-discover; without one a video URL fails."),
            _f("media_transcriber_model", "video · whisper size", "text",
               placeholder="small",
               help="Whisper model size used for the transcript."),
            _f("embed_batch", "embedding batch size", "int", min=1, max=512,
               help="Chunks sent to the embedding model per request."),
        ],
    },
    {
        # 2026-12-18 (operator: "NO HARDCODE EVERYWHERE … shall be synced real time
        # with config files"): every number the RETRIEVAL path decides with was a
        # literal in memory/knowledge.py + friends. They are config keys now, read
        # live on each call (indexcfg.load_config has no cache), and editable here —
        # the bounds below are BOTH the form max and the server validation.
        "file": "index.yaml", "id": "retrieval", "panel": "knowledge",
        "title": "Retrieval tuning",
        "help": ("How the knowledge base picks, ranks and returns what it finds. "
                 "Every value is re-read on each search — no restart."),
        "fields": [
            _i("knowledge_auto_preview_chars", "auto-route · preview chars",
               1, 1000000,
               help="Chars of a new source analysed when routing it to a notebook."),
            _i("knowledge_route_terms", "auto-route · tokens", 1, 100,
               help="Distinctive tokens the routing decision compares."),
            _fl("knowledge_route_min_cov", "auto-route · min coverage", 0, 1,
                help="Share of the tokens a notebook must already hold to receive "
                     "a new source."),
            _fl("knowledge_route_min_margin", "auto-route · min margin", 0, 1,
                help="Lead the winner needs over the runner-up notebook."),
            _i("knowledge_lex_window_mult", "lexical window · ×k", 1, 100,
               help="Candidates the keyword branch fetches, as a multiple of k."),
            _i("knowledge_lex_window_min", "lexical window · floor", 1, 10000,
               help="Smallest candidate window the keyword branch uses."),
            _i("knowledge_semantic_window_mult", "semantic window · ×k", 1, 100,
               help="Candidates the vector branch fetches, as a multiple of k."),
            _i("knowledge_semantic_window_min", "semantic window · floor", 1, 10000),
            _fl("knowledge_min_cos", "semantic-only floor (cosine)", 0, 1,
                help="A row with no keyword hit must clear this to enter."),
            _i("knowledge_read_chars", "read source · chars", 1, 10000000,
               help="Text `knowledge read_source` returns by default."),
            _i("knowledge_read_max_chars", "read source · hard cap", 1, 10000000,
               help="Largest text read_source may return."),
            _fl("knowledge_bm25_text", "bm25 weight · text", 0, 100),
            _fl("knowledge_bm25_name", "bm25 weight · name", 0, 100,
                help="Higher than the text weight by default, so a symbol or file "
                     "name outranks a passing mention."),
            _fl("knowledge_bm25_path", "bm25 weight · path", 0, 100),
            _i("knowledge_tool_max_chars", "agent tool · chars returned", 100, 10000000,
               help="How much text the `knowledge` tool returns per call."),
            _i("knowledge_tool_k_max", "agent tool · max k", 1, 1000,
               help="Largest `k` the `knowledge` tool accepts."),
            _i("embed_timeout_s", "embedding · timeout (s)", 1, 3600),
            _i("codeindex_fresh_window_s", "code index · fresh window (s)", 0, 86400,
               help="How long a built index counts as fresh before a re-walk."),
            _fl("autoidx_startup_delay_s", "background index · start delay (s)",
                0, 3600),
            _fl("autoidx_poll_min_s", "background index · poll floor (s)", 0.5, 3600),
            _fl("autoidx_poll_max_s", "background index · poll ceiling (s)",
                0.5, 86400),
        ],
    },
    {
        # 2026-11-05: the retrieval re-ranker is a MODEL choice (which
        # cross-encoder, how many candidates, the relevance floor), so it belongs
        # to the Models panel exactly like embedding.yaml — never the generic
        # Config form.
        "file": "rerank.yaml", "id": "rerank", "panel": "models",
        "title": "Re-ranker · tuning",
        "help": ("A cross-encoder scores every retrieved passage TOGETHER with the "
                 "query, so the passages that ANSWER it rise to the top of what "
                 "enters the prompt. It reorders candidates that BM25+vector search "
                 "already found — it never invents one — and it costs one small "
                 "model call per retrieval. Off = rank fusion only. The MODEL itself "
                 "is a live picker above (Settings ▸ Models ▸ Re-ranker model); the "
                 "values here are the stage's knobs."),
        "fields": [
            _f("enabled", "rerank retrieval hits", "bool"),
            # 2026-11-05: the model is a MODEL CHOICE, so it is written by the live
            # picker above like every other picker on this panel. Here it is a
            # read-only pointer — ONE writer per value (the Routing card's
            # summarizer/architect cells do exactly the same).
            _f("model", "re-ranker model", "text", wide=True, owned=True,
               placeholder="openrouter:voyageai/rerank-2.5-lite",
               help="Set with the Re-ranker model picker above — live, one writer. "
                    "A chat model here resolves to nothing and the stage is skipped."),
            # Labels are short because these knobs share a two-column sheet with the
            # live picker above; the sentence that explains each one stays in `help`.
            _f("candidates", "candidates sent", "int",
               min=2, max=200,
               help="How many fused hits reach the cross-encoder — it bounds the "
                    "token bill: hits beyond it keep their fusion order and follow "
                    "the re-ranked ones."),
            _f("top_n", "passages kept", "int", min=1, max=100,
               help="How many survive. The rest are dropped — the cross-encoder saw "
                    "and ranked them."),
            _f("min_score", "min relevance", "float",
               min=0, max=1,
               help="0 = keep every returned passage. Raise it to let a weak result "
                    "set come back EMPTY rather than merely poor."),
            _f("timeout_secs", "timeout (s)", "int", min=1, max=60,
               help="A slow re-ranker must not hold a turn hostage: on timeout the "
                    "retrieval keeps its own order."),
            _f("doc_chars", "chars per passage", "int", min=100, max=20000,
               help="Per-passage character cap sent to the model."),
        ],
    },
    {
        # 2026-12-18 (operator: "devi aggiungere anche il modello da usare per la
        # trascrizione … small large medium oppure uno … config sincronizzato con la
        # WebUI"): which whisper weights the microphone loads was a hardcoded
        # hardware default. It is a config key now (config/voice.yaml <- sparse
        # overlay, mtime-cached in voice.stt_config) and editable HERE, in the Models
        # panel next to the other model pickers. A save applies to the NEXT
        # transcription: no restart.
        "file": "voice.yaml", "id": "voice", "panel": "models",
        "title": "Voice (transcription & replies)",
        "help": ("The microphone is transcribed by whisper ON THIS MACHINE. `model` is "
                 "the weights it loads (empty = the hardware default: large-v3-turbo "
                 "on a CUDA GPU, small on CPU); `device` is where it runs — `auto` "
                 "checks the GPU's FREE memory first and drops to CPU with the "
                 "CPU-sized model when the weights do not fit. `tts_engine` picks what "
                 "SPEAKS replies (`auto` prefers Coqui XTTS v2 when onboarded, else the "
                 "piper packs); `reply_voice` is the piper pack, and the `xtts_*` keys "
                 "onboard Coqui XTTS (interpreter, built-in speaker, or a clip to clone)."),
        "fields": [],      # filled per whisper-cache inventory in sections()
    },
    {
        "file": "compaction.yaml", "id": "compaction", "panel": "compaction",
        "title": "Compaction",
        "help": ("One shared policy for automatic and manual compaction. A transcript "
                 "larger than `input cap` is summarized part by part; the parts are "
                 "merged, bounded by `max parts`. These values are global, not "
                 "session-specific."),
        "fields": [
            _f("trigger_pct", "auto trigger (%)", "int", min=1, max=100),
            _f("target_pct", "auto target (%)", "int", min=0, max=99),
            _f("keep_recent", "keep recent messages", "int", min=1, max=50),
            _f("keep_recent_min_tokens", "keep recent tail floor (tokens)", "int",
               min=0, max=200000,
               help="Hybrid tail: the newest `keep recent` MESSAGES are kept "
                    "verbatim, then the tail expands backwards until it holds "
                    "at least this many TOKENS (capped by the model window). "
                    "0 = message count only."),
            _f("summarizer.mode", "compaction mode", "select",
               options=["llm", "extractive"],
               help="C-1 (CliffCompaction): `llm` summarizes the older turns with "
                    "a model call; `extractive` truncates them mechanically with "
                    "NO model call (the paper's 'truncate, never rephrase')."),
            _f("summarizer.input_max_chars", "input cap (chars)", "int",
               min=1000, max=1000000),
            _f("summarizer.output_max_chars", "output cap (chars)", "int",
               min=200, max=100000),
            _f("summarizer.max_parts", "max parts per compaction", "int",
               min=1, max=64,
               help="Upper bound on the summarizer calls one compaction may make."),
            _f("overflow_note", "overflow note", "bool",
               help="P1/N9: when compaction/trimming cannot fit the prompt in the "
                    "model window, leave a durable `context_overflow_after_"
                    "compaction` note in the transcript. Observability only — "
                    "never blocks a turn."),
            _f("summarizer.instruction", "instruction", "textarea",
               rows=10, help="Reply language follows the transcript."),
        ],
    },
    {
        "file": "routing.yaml", "id": "routing", "panel": "models",
        "title": "Routing · backup table",
        "help": ("Backup table for the ONE routing list. The live file is "
                 "config/routing.local.yaml and Settings ▸ Models edits it in its "
                 "single list; this form edits the same values (model, pattern and "
                 "fallbacks per role, global fallbacks, quota cooldown, cost lock) "
                 "and saves through routing.save_config into that same live file. "
                 "There is no second list and no hidden default: an empty role "
                 "is unset."),
        "fields": [],          # filled per role in sections()
    },
    {
        # 2026-11-22 (round 166): the small-first cascade is a MODEL-SPEND policy,
        # so its knobs belong to the Models panel next to Routing — one form, one
        # writer (`harness/model_cascade.py` owns the merge with its gitignored overlay).
        "file": "cascade.yaml", "id": "cascade", "panel": "models",
        "title": "Model cascade · cheap first, escalate on trouble",
        "help": ("Run the turn on the cheap model and escalate ONCE, mid-turn, only "
                 "when the loop's own evidence fires (a failure streak, a repeated "
                 "state-action pair, invalid output, or a wall-clock budget). Off by "
                 "default: an empty `small`/`large` pair leaves every turn on the "
                 "chosen model. The wall-clock price of a fallback is real, so "
                 "`interactive` can keep it off chat turns."),
        "fields": [
            _f("enabled", "enabled", "bool"),
            _f("small", "cheap model", "text", wide=True,
               placeholder="openrouter:vendor/cheap-model"),
            _f("large", "strong model", "text", wide=True,
               placeholder="openrouter:vendor/strong-model"),
            _f("interactive", "apply to interactive turns", "bool"),
            _f("escalate.failure_streak", "escalate after N failures", "int",
               min=0, max=20, help="0 = this signal never escalates."),
            _f("escalate.same_obs", "escalate after N repeats", "int",
               min=0, max=20, help="The same observation twice means the action is stuck."),
            _f("escalate.invalid_streak", "escalate after N invalid outputs", "int",
               min=0, max=20),
            _f("escalate.wall_seconds", "escalate after N seconds", "int",
               min=0, max=86400, help="0 = no wall-clock trigger."),
        ],
    },
    {
        "file": "decisions.yaml", "id": "decisions", "panel": "harness",
        "title": "Decision layer & speculation",
        "help": ("A pluggable cheap-model layer in front of the loop (route / prune / "
                 "validate). `null` is a strict no-op; every hook fails open."),
        "fields": [
            _f("enabled", "enabled", "bool"),
            _f("mode", "mode", "select", options=["null", "heuristic", "local"]),
            _f("speculative.enabled", "speculative prefetch", "bool"),
            _f("speculative.k", "how many tools to predict", "int", min=1, max=16),
            _f("speculative.readonly_only", "read-only tools only", "bool"),
        ],
    },
    {
        # 63f858f3f44e: the @aish_reganti optimization layer's semantic answer cache
        # (S-2026-12-04-005; arXiv:2601.06007, arXiv:2601.16286). Content-addressed
        # (full message list + model + offered tools); never caches a tool CALL;
        # OFF by default. Writes the SAME sparse overlay the Harness/Tools panels
        # use, then hot-reloads — so the switch is live with no restart.
        "file": "tools.yaml", "id": "answer_cache", "panel": "harness",
        "title": "Answer cache",
        "help": ("Reuse a stored answer for a REPEATED identical model request instead "
                 "of paying the provider again. Content-addressed: the key is the full "
                 "message list + model + offered tools, so a hit only ever replays an "
                 "answer for the same request. A tool CALL is never cached — only a "
                 "plain final answer. Off = no behaviour change."),
        "fields": [
            _f("answer_cache.enabled", "enable the answer cache", "bool",
               help="Replay a stored answer for a repeated identical request."),
            _f("answer_cache.ttl_secs", "entry lifetime (seconds)", "int",
               min=0, max=604800,
               help="A stored answer older than this is ignored. 0 = never expires."),
            _f("answer_cache.max_entries", "max entries", "int", min=0, max=100000,
               help="Oldest entries are dropped past this cap."),
        ],
    },
    {
        # G6: the opt-in OpenAI-compatible "agent as model" endpoint
        # (interop/agent_model.py). OFF by default; while false the route does
        # not exist. Rides the same bearer token as every /api path.
        "file": "tools.yaml", "id": "agent_model", "panel": "harness",
        "title": "Agent as model",
        "help": ("Expose ONE session as an OpenAI-compatible chat model at "
                 "POST /v1/chat/completions: an external client names a session and "
                 "gets one turn back. Off by default — while false the route does "
                 "not exist."),
        "fields": [
            _f("agent_model.enabled", "enable the endpoint", "bool",
               help="Serve POST /v1/chat/completions. Off = the route is absent."),
            _f("agent_model.timeout_secs", "turn timeout (seconds)", "int",
               min=1, max=3600,
               help="How long to wait for the turn before a 504."),
        ],
    },
    {
        # 2026-12-05 (operator: "switcha in automatico ... non voglio hardcodare
        # lingue"): one knob for the language the harness asks a model to WRITE IN
        # for text it generates on the operator's behalf — the Turn.* group
        # titles/justifications (the 🏷 button, the `chapters` tool). DEFAULT `auto`
        # = follow each request's own language; set a name (English/Italian/…) to
        # PIN every label. Read by `registry.output_language`.
        "file": "tools.yaml", "id": "language", "panel": "harness",
        "title": "Output language",
        "help": ("The language generated labels are written in — the Turn.* group "
                 "titles and one-line justifications named by the 🏷 button and the "
                 "`chapters` tool. `auto` (default) follows each request's own "
                 "language; a language name such as English or Italian pins EVERY "
                 "label to it. On the agent path a project rule that names a language "
                 "wins, because the agent reads the rules."),
        "fields": [
            _f("language.output", "language", "text", wide=True,
               placeholder="auto",
               help="`auto` (default) = match each request's own language. Or a "
                    "language name to pin every label: English, Italian, German, …"),
        ],
    },
    {
        "file": "jobs.yaml", "id": "jobs", "panel": "harness",
        "title": "Team jobs \u00b7 org depth",
        "help": ("A team job is goal + who you give it to. The assignee's ORG SUBTREE "
                 "becomes the team and every member becomes a numbered subjob "
                 "(J8.1, J8.2 \u2026); a member who reports to another member nests "
                 "under that lead (J8.1.1), so the ids mirror the organigram. "
                 "`org depth` caps how many levels one job covers (1 = assignee + "
                 "direct reports); `max subjobs` is the hard ceiling per job; "
                 "`max parallel workers` bounds how many run at once."),
        "fields": [
            _f("subjob_depth", "org depth (levels)", "int", min=1, max=6,
               help="1 = the assignee plus its direct reports. 2-6 = the whole "
                    "branch, with nested subjob ids."),
            _f("max_subjobs", "max subjobs per job", "int", min=1, max=512,
               help="Hard ceiling: members past this are left out of the run."),
            _f("max_parallel_subjobs", "max parallel workers", "int", min=0, max=512,
               help="How many workers of ONE job run AT ONCE. 0 = unlimited (every "
                    "worker whose deps are done starts immediately). Lower it (e.g. 4) "
                    "when a wide job thrashes the router on a single-GPU host."),
            _f("retention_days", "finished jobs kept (days)", "int", min=0, max=3650,
               help="How many DAYS a FINISHED job is kept before the sweep reaps it "
                    "(done / partial / error only — work in flight is never touched; a "
                    "job whose whole crew has been released is reaped at any age, even "
                    "at 0). 0 = no age rule. On demand: `forge.py jobs prune`."),
            _f("handoff.max_hops", "handoff hop cap", "int", min=0, max=100000,
               help="Hard cap on handoff hops per trail (jobs.handoff.max_hops). "
                    "0 = no cap — the shipped default, so nothing is refused "
                    "until you declare a cap. Read live on every handoff."),
            _sl("handoff.fields", "handoff forwarded fields",
                help="Payload fields a handoff may forward (jobs.handoff.fields), "
                     "comma-separated. Empty = forward as-is. A surviving "
                     "projected `text` governs the stored body. Topology/schema "
                     "stay YAML-only by design (documents, not form scalars)."),
        ],
    },
    {
        "file": "scheduler.yaml", "id": "scheduler", "panel": "harness",
        "title": "Scheduler \u00b7 proactive jobs",
        "help": ("The proactive clock (core/scheduler.py): time-based jobs that "
                 "fire on their own — a daily health check, an expiry watch. "
                 "Only the SCALAR knobs are form fields here; the `jobs` and "
                 "`watch` LISTS stay in config/scheduler.yaml by design (a list "
                 "of jobs is a document, not a form — edit it in Settings \u25b8 "
                 "Config or on disk, it is hot-reloaded). Saves land in the "
                 "gitignored scheduler.local.yaml overlay."),
        "fields": [
            _b("enabled", "scheduler enabled",
               help="Off = the tick loop runs nothing, due jobs are skipped."),
            _i("tick_seconds", "tick interval (s)", 5, 3600,
               help="How often the scheduler wakes to look for due jobs."),
            _i("interrupt_budget_per_day", "interrupt budget / day", 0, 100,
               help="How many `immediate` deliveries may interrupt per day. "
                    "Past the budget an immediate degrades to telegram_summary. "
                    "telegram_summary and silent never spend this budget."),
            _i("expiry_warn_days", "expiry warning window (days)", 0, 365,
               help="expiry_watch flags a watch entry this many days before "
                    "its date (overdue entries are flagged too)."),
            _f("jobs", "jobs (list, YAML only)", "rows",
               item=[_t("id", "id"), _t("kind", "kind"),
                     _t("cron_minute_of_day", "cron minute of day"),
                     _t("interval_minutes", "interval minutes"),
                     _t("delivery", "delivery"), _b("enabled", "enabled")],
               help="Declared in config/scheduler.yaml — see the help above."),
            _f("watch", "expiry watch (list, YAML only)", "rows",
               item=[_t("label", "label"), _t("date", "date (YYYY-MM-DD)")],
               help="Declared in config/scheduler.yaml — see the help above."),
        ],
    },
    {
        "file": "devices.yaml", "id": "devices", "panel": "harness",
        "title": "Devices \u00b7 tool surface (gap P5)",
        "help": ("The devices the harness may reach as a tool "
                 "(tools/devices.py): Tailscale SSH into Termux. Only the "
                 "scalar timeout is a form field here; the `devices` LIST "
                 "(name, ssh alias, per-device action permissions, the "
                 "allow_notify gate for the one write action) stays in "
                 "config/devices.yaml by design, with a gitignored "
                 "devices.local.yaml overlay."),
        "fields": [
            _i("timeout_seconds", "device call timeout (s)", 5, 120,
               help="Timeout for one device action; an asleep device "
                    "answers with an honest unreachable error."),
            _f("devices", "devices (list, YAML only)", "rows",
               item=[_t("name", "name"), _t("ssh_alias", "ssh alias"),
                     _t("actions", "actions"), _b("allow_notify", "allow notify")],
               help="Declared in config/devices.yaml - see the help above."),
        ],
    },
    {
        "file": "trace_policy.yaml", "id": "trace_policy", "panel": "harness",
        "title": "Trace policy \u00b7 single-trace safety",
        "help": ("Per-trace guardrails (Local-Allow-Global-Deny): delegation "
                 "revalidation (C5), cumulative consent (C4) and the note-only "
                 "intent fence (C1). Escalation only \u2014 these rules never deny, "
                 "and purpose (C2) cannot be enforced per-trace by design."),
        "fields": [
            _f("enabled", "enabled", "bool"),
            _f("delegation_revalidation", "delegation revalidation (C5)", "bool",
               help="A cited subagent id that names nothing escalates auto to required."),
            _f("consent_budget", "cumulative consent budget (C4)", "int", min=0, max=10000,
               help="Executed mutating calls before every auto needs approval. 0 = off."),
            _f("intent_fence", "intent fence notes (C1)", "bool",
               help="Note-only: a subject never named in the run goal earns a harness note, never a block."),
        ],
    },
    {
        # 2026-12-05 (operator: "all the caps and every number shall not be hardcoded …
        # and each value in the config file … shall be also selectable in the webui by
        # hand by the user somewhere"). `DEDICATED` claimed `tools.yaml ▸ context` for
        # "Settings ▸ Harness" while the panel rendered NONE of its keys: the strength
        # of a turn could only be changed by hand-editing YAML. This card closes that
        # hole for the numbers that decide HOW MUCH WORK a turn may do.
        # Binding: `agent.py` binds these at import (`CHAT_TOOL_MAX_STEPS = ctx_limits
        # .get(...)`) because a turn reads them on every loop; `settings._save` calls
        # `configfiles.refresh`, which re-binds them (`context_limits.refresh`), so a
        # save is ACTIVE on the next turn — no restart.
        "file": "tools.yaml", "id": "turn_budgets", "panel": "harness",
        "title": "Turn budgets · per-round caps",
        "help": ("How much work ONE turn may do before the harness closes it. These are the "
                 "numbers that decide whether a research/audit turn can finish in one round "
                 "or stops half-done. A save applies to the NEXT turn — the harness re-reads "
                 "them when the file is saved, so no restart is needed."),
        "fields": [
            _f("context.chat_tool_steps", "real tool calls per round", "int", min=1, max=512,
               help="Tool calls a round may spend on REAL work. Too low and a multi-phase "
                    "turn is cut mid-way; `chat_tool_iters` must stay above this x keepgoing."),
            # 2026-12-15 (evo/subagent-cap-headroom raised `context.chat_tool_iters`
            # 360 -> 4200 in `config/tools.yaml`, above steps x keepgoing_max = 4096, but
            # left THIS bound at 4096): the shipped value then tripped Diagnostics with
            # "Invalid saved setting". The bound must admit the value the field's own rule
            # describes: steps max (512) x keepgoing_max (16) = 8192, so 16384 keeps
            # "above the product" true with bookkeeping headroom.
            _f("context.chat_tool_iters", "iterations per round (bookkeeping included)", "int",
               min=1, max=16384,
               help="Hard backstop on total loop iterations of one round — real steps PLUS "
                    "bookkeeping (todo writes, retries, verifier bounces). Must stay above "
                    "tool calls x keepgoing_max or it preempts the continuation loop."),
            _f("context.plan_first_steps", "plan-first threshold (tool calls)", "int",
               min=0, max=128,
               help="After this many real tool calls in a turn with NO task list, the harness "
                    "grants ONE round asking for the plan instead of closing as complete. "
                    "0 = never demand a plan."),
            _f("context.plan_tool_steps", "tool calls of a plan-only round", "int", min=1, max=128,
               help="The narrower budget of a turn whose only job is to plan."),
            _f("context.chat_close_actions", "closing rounds", "int", min=0, max=64,
               help="Extra rounds granted when the model keeps emitting valid actions instead "
                    "of the prose answer the harness asked for."),
            # 2026-12-15 (same change raised `context.subagent_wait_secs` 14400 -> 144000
            # for a 10000-step child): 86400 (1 day) fell below the shipped value, so
            # Diagnostics flagged it. 604800 (7 days) matches this file's existing
            # ceiling convention and leaves the wall clock the real governor.
            _f("context.subagent_wait_secs", "subagent wait (s)", "int", min=30, max=604800,
               help="How long a delegated subagent is awaited before it counts as lost."),
            _f("context.fanout_max_steps", "steps named in a fan-out directive", "int",
               min=1, max=32,
               help="How many INDEPENDENT open steps the FAN-OUT directive names when it asks "
                    "for one batch of subagents (the rest are counted as “… +N more”)."),
            _f("context.open_todo_brief_limit", "open steps in the continuation brief", "int",
               min=1, max=64,
               help="How many open steps the continuation/pivot brief lists by id before it "
                    "summarises the rest."),
        ],
    },
    {
        # The other half of `context`: the caps that bound what ENTERS the prompt and what a
        # tool result may bring back. Same operator point as the card above.
        "file": "tools.yaml", "id": "prompt_caps", "panel": "harness",
        "title": "Prompt and output caps",
        "help": ("Caps on what enters the model's context and what a tool may return. Lower "
                 "them to spend less per turn and lose detail; raise them when a read or a "
                 "command is being truncated before the part you need. A save applies to "
                 "the next turn — no restart."),
        "fields": [
            _f("context.tool_obs_limit", "tool observation cap (chars)", "int", min=500, max=200000,
               help="A tool observation longer than this is off-loaded to a file."),
            _f("context.render_max", "chat render cap (chars)", "int", min=1000, max=2000000,
               help="How much of a tool result the chat renders in full."),
            _f("context.offload_head", "off-load head (chars)", "int", min=0, max=50000,
               help="Head kept inline when an observation is off-loaded to a file."),
            _f("context.offload_tail", "off-load tail (chars)", "int", min=0, max=50000,
               help="Tail kept inline when an observation is off-loaded to a file."),
            _f("context.history_log_max", "history log entry cap (chars)", "int",
               min=1000, max=20000000,
               help="Per-entry cap of the session's lossless history log — the copy "
                    "`context grep` can still search after compaction. Above it the "
                    "entry is cut and the off-load file is the only complete copy."),
            _f("context.offload_window_min", "off-load read-back window min (lines)", "int",
               min=1, max=100000,
               help="Floor of the line window the off-load note suggests for a read-back."),
            _f("context.offload_window_max", "off-load read-back window max (lines)", "int",
               min=1, max=1000000,
               help="Ceiling of that window. Generous by default: it is already sized to "
                    "fit the observation budget, so a higher ceiling means fewer read-back "
                    "round trips."),
            _f("context.reference_max_chars", "reference block cap (chars)", "int",
               min=500, max=200000,
               help="Cap on the reference block (files/attachments) injected into the prompt."),
            _f("context.reference_role_max_chars", "reference cap per role (chars)", "int",
               min=200, max=100000,
               help="Per-role cap inside the reference block."),
            _f("context.skills_prompt_max_chars", "skills index cap (chars)", "int",
               min=200, max=50000,
               help="Cap on the always-on skills index in the prompt."),
            _f("context.memory_prompt_max_chars", "memory block cap (chars)", "int",
               min=200, max=50000,
               help="Cap on the memory lessons injected into the prompt."),
            _f("context.memory_item_chars", "chars per memory item", "int", min=20, max=2000,
               help="How long one injected memory line may be."),
            _f("context.memory_lessons_cap", "memory items", "int", min=0, max=64,
               help="How many memory lessons are injected at most."),
            _f("context.rules_prompt_max_bytes", "rules file cap (bytes)", "int",
               min=1024, max=8388608,
               help="A rules file larger than this is refused rather than pasted into the prompt."),
            _f("context.shell_capture_max", "shell output cap (bytes)", "int",
               min=1000, max=20000000,
               help="Output captured from one shell command before it is truncated."),
            _f("context.fs_read_max_bytes", "fs.read default (bytes)", "int",
               min=1000, max=20000000,
               help="How much one file read returns when no explicit range is given."),
            _f("context.sandbox_max_output_bytes", "sandbox output cap (bytes)", "int",
               min=1000, max=20000000,
               help="Output cap of the sandboxed executor."),
            _f("context.acceptance_max_predicates", "acceptance predicates", "int",
               min=1, max=200,
               help="How many acceptance predicates one check may carry."),
            _f("context.acceptance_max_predicate_len", "acceptance predicate length", "int",
               min=20, max=2000,
               help="Max characters of one acceptance predicate."),
            _f("context.acceptance_missing_items", "missing items reported", "int",
               min=1, max=64,
               help="How many missing acceptance items are listed."),
            _f("context.acceptance_missing_chars", "chars per missing item", "int",
               min=20, max=2000,
               help="How long each reported missing item may be."),
        ],
    },
    {
        # 2026-12-07 (operator: "perche la pagina mostra solo 500 … niente
        # hardcoding, settabile dalla webui"). The My Artifacts list cap was a 500
        # literal in the WebUI and a `min(2000, …)` clamp in `tools/edits.py`. It is
        # now ONE config value (`tools.yaml ▸ limits.artifacts_list_limit`) — this
        # card edits it, and `edits._artifact_limit` bounds every request with it, so
        # a save applies to the NEXT view with no restart.
        "file": "tools.yaml", "id": "artifacts_list", "panel": "harness",
        "title": "My Artifacts · list cap",
        "help": ("How many file rows the My Artifacts page lists in ONE view (this "
                 "session's folder, or every session's folders). When a folder holds "
                 "more, the page says “N of TOTAL files” and names this cap. Read when "
                 "the view is loaded, so a change applies to the next view."),
        "fields": [
            _f("limits.artifacts_list_limit", "files listed per view", "int",
               min=1, max=200000,
               help="Raise it to list a whole large workspace. The folder SCAN has "
                    "its own bound; this decides only how many ROWS the page shows."),
        ],
    },
    {
        # 2026-12-12: the persistent-terminal pool was raw-YAML-only. Read from
        # `registry.section_config('shell')` per shell start (`tools/term.py`).
        "file": "tools.yaml", "id": "shell_pool", "panel": "harness",
        "title": "Terminal pool",
        "help": ("How many persistent shells stay alive, when an idle one is reaped, "
                 "how much output is kept, and which env vars it may inherit."),
        "fields": [
            _i("shell.max_shells", "terminal shells", 1, 64),
            _i("shell.idle_timeout_secs", "idle reap (s)", 30, 86400),
            _i("shell.backlog", "output backlog (lines)", 100, 1000000),
            _sl("shell.env_passthrough", "env passthrough"),
        ],
    },
    {
        # 2026-12-12 (operator: "all config files and all parameters selectable by
        # webui 1:1 … check and fix if no"): these six tools.yaml blocks were
        # raw-YAML-only. They are read through `registry.section_config` (overlay
        # aware) and `context_limits`, so a field here is live on the next call — no
        # restart, and the shipped file keeps its comments (sparse overlay).
        "file": "tools.yaml", "id": "router_io", "panel": "harness",
        "title": "Router & model I/O",
        "help": ("Timeouts, retries, token windows and the repeat guard for every call "
                 "to the router and the model. Read per request."),
        "fields": [
            _i("limits.router_retries", "router retries", 0, 20),
            _fl("limits.router_backoff", "retry backoff (s)", 0, 60),
            _fl("limits.router_backoff_max", "retry backoff max (s)", 0, 600),
            _fl("limits.router_backoff_jitter", "backoff jitter (0-1)", 0, 1),
            _i("limits.model_load_timeout_secs", "model load timeout (s)", 5, 7200),
            _fl("limits.router_idle_timeout_secs", "router idle timeout (s)", 1, 3600),
            _fl("limits.connect_timeout_secs", "connect timeout (s)", 0.1, 120),
            _i("limits.max_tokens", "max output tokens", 64, 1000000),
            _i("limits.context_reserve", "context reserve (tokens)", 0, 200000),
            _fl("limits.compact_force_ratio", "force-compact ratio", 0, 1),
            _i("limits.summarizer_max_chars", "summarizer max chars", 500, 1000000),
            _i("limits.context_budget", "context budget (tokens)", 1000, 10000000),
            _i("limits.context_keep_recent", "keep recent turns", 0, 200),
            _i("limits.context_retrieval_k", "retrieval k", 0, 100),
            _b("limits.repeat_guard_enabled", "repeat guard"),
            _i("limits.repeat_min_period", "repeat min period", 1, 10000),
            _i("limits.repeat_max_period", "repeat max period", 1, 10000),
            _i("limits.repeat_limit", "repeat limit", 1, 100),
            _i("limits.http_max_body_bytes", "HTTP body cap (bytes)", 1024,
               1073741824),
            _fl("limits.chat_stream_idle_secs", "chat stream idle (s)", 1, 7200),
            # 2026-12-13: the liveness sweep bound (events._stale_turn_secs) — a
            # registered turn with no event for this long is swept as stalled. The
            # reader floors it at 60, so the field's min matches that floor.
            _fl("limits.turn_stale_secs", "turn stale (s)", 60, 86400),
            _fl("limits.think_flush_secs", "thinking flush (s)", 0.01, 5),
            _i("limits.think_live_cap", "live thinking cap", 0, 1000000),
        ],
    },
    {
        "file": "tools.yaml", "id": "retention", "panel": "harness",
        "title": "Storage & retention",
        "help": ("How many events, threads, memory records and offloaded files are kept, "
                 "and the skill-install / workspace-edit bounds. Read per call."),
        "fields": [
            _i("limits.feed_replay_max", "feed replay cap", 1, 100000),
            _i("limits.events_keep", "events kept", 1000, 100000000),
            _fl("limits.events_prune_secs", "events prune (s)", 1, 86400),
            _i("limits.feed_events_max", "feed events per page", 1, 100000),
            _i("limits.prune_batch", "prune batch", 1, 10000000),
            _i("limits.tool_event_max", "tool event chars", 100, 1000000),
            _i("limits.journal_max_chars", "run journal line chars", 100, 1000000),
            _i("limits.thread_digest_max", "thread digest chars", 100, 100000),
            _i("limits.thread_line_max", "thread line chars", 20, 10000),
            _i("limits.thread_groups_max", "thread groups", 10, 100000),
            _i("limits.memory_core_max", "memory core chars", 100, 100000),
            _i("limits.memory_max_records", "memory records", 1, 100000),
            _i("limits.offload_keep_files", "offloaded files kept", 0, 100000),
            _fl("limits.offload_keep_days", "offloaded files kept (days)", 0, 3650),
            # 2026-12-18: ONE home for both cost ledgers' retention
            # (`model/costs.py`, `memory/costlog.py`), read live via context_limits.
            _i("limits.cost_retention_days", "cost history kept (days)", 1, 3650),
            # 2027-01-01: the two self-improvement ledgers got their bound (they were
            # the only stores that grew with every turn and never shed a row).
            _i("limits.optimizer_log_keep", "optimizer runs kept", 10, 1000000),
            _i("limits.attribution_keep", "memory attribution records kept", 10, 1000000),
            _i("limits.fs_edit_max_edits", "edits per call", 1, 10000),
            _b("limits.fs_edit_stale_guard", "refuse a stale edit"),
            # 2026-12-31 (tool-efficiency): serve a plain read-only `shell`
            # command with the native tool (no process) instead of bash.
            _b("limits.shell_rewrite_reads", "serve a plain read natively"),
            _i("limits.skill_max_zip_bytes", "skill zip cap (bytes)", 1024,
               1073741824),
            _i("limits.skill_max_unzip_bytes", "skill unpacked cap (bytes)", 1024,
               4294967296),
            _i("limits.skill_max_files", "skill files", 1, 100000),
            _fl("limits.graph_orphan_days", "graph orphan days", 0, 3650),
            _i("limits.job_retries", "job retries", 0, 20),
            _fl("limits.job_resuming_window_secs", "job resuming window (s)", 0, 86400),
            _f("limits.handoff_max_hops", "handoff hop cap (fallback)", "int",
               min=0, max=100000,
               help="Pure-function fallback for handoff_policy.budget_ok when a "
                    "caller passes no cap. The LIVE handoff cap is "
                    "jobs.handoff.max_hops (Team jobs card); this never overrides "
                    "it. 0 = no cap."),
            _f("limits.session_inbox_max_events", "session inbox events kept", "int",
               min=0, max=1000000,
               help="Per-session SessionInbox ledger cap: oldest consumed events "
                    "are trimmed past it (pending/applied never trimmed). "
                    "0 = unbounded. Read live on every append."),
            _i("limits.team_local_slots", "local team slots", 1, 64),
            _b("limits.require_heldout", "require a held-out check"),
            _b("limits.tls_enabled", "TLS"),
        ],
    },
    {
        "file": "tools.yaml", "id": "loop_guard", "panel": "harness",
        "title": "Loop detection",
        "help": ("Stops a run that repeats the same call. Read from "
                 "`registry.section_config('loop_detection')` on every step."),
        "fields": [
            _b("loop_detection.enabled", "enabled"),
            _i("loop_detection.window", "window (calls)", 1, 1000),
            _i("loop_detection.warn", "warn at", 1, 10000),
            _i("loop_detection.hard", "hard stop at", 1, 10000),
            _i("loop_detection.per_tool.shell.warn", "shell · warn at", 1, 10000),
            _i("loop_detection.per_tool.shell.hard", "shell · hard stop at", 1, 10000),
        ],
    },
    {
        "file": "tools.yaml", "id": "evo_knobs", "panel": "harness",
        "title": "Self-evolution worktrees",
        "help": ("Where `evolve` creates a worktree and which branch it merges back to. "
                 "The write SWITCH itself is Tools & approvals ▸ allow Nucleous write."),
        "fields": [
            _t("evo.worktrees_root", "worktrees root"),
            _t("evo.base_branch", "base branch"),
            _t("evo.merge_branch", "merge branch"),
            _t("evo.remote", "remote"),
        ],
    },
    {
        "file": "tools.yaml", "id": "native_tools", "panel": "models",
        "title": "Native tool calling",
        "help": ("Let the model call tools through the provider's own tool API instead "
                 "of the text protocol. Off = the text protocol for every model."),
        "fields": [
            _b("llm.native_tools", "native tool calling"),
            _i("llm.native_tools_max", "tools offered per turn", 1, 512),
        ],
    },
    {
        "file": "tools.yaml", "id": "telegram_knobs", "panel": "channels",
        "title": "Telegram transport",
        "help": ("Poll cadence, preview caps and page sizes for the Telegram channel. "
                 "The bot itself is paired in the Channels panel."),
        "fields": [
            _i("telegram.poll_timeout_secs", "poll timeout (s)", 1, 120),
            _i("telegram.edit_throttle_ms", "edit throttle (ms)", 0, 10000),
            _i("telegram.max_message_chars", "message cap (chars)", 100, 4096),
            _i("telegram.pair_code_ttl_secs", "pair code TTL (s)", 30, 86400),
            _i("telegram.typing_heartbeat_secs", "typing heartbeat (s)", 1, 60),
            _i("telegram.think_preview_chars", "thinking preview chars", 40, 10000),
            _i("telegram.verbose_preview_chars", "verbose preview chars", 40, 10000),
            _i("telegram.models_page_size", "models page size", 1, 100),
            _i("telegram.skills_page_size", "skills page size", 1, 100),
            _sl("telegram.allowed_updates", "allowed update kinds"),
        ],
    },
    {
        "file": "tools.yaml", "id": "egress", "panel": "sandbox",
        "title": "Network egress allowlist",
        "help": ("Destination hosts a tool may reach. EMPTY means the control is OFF "
                 "(any host allowed) — it is an allowlist, not a firewall."),
        "fields": [
            _sl("egress.allow_hosts", "allowed hosts"),
        ],
    },
    {
        # 2026-12-12: the Marketplace knobs had NO editor at all (raw YAML only).
        # `catalogs` stays out on purpose: catalogues are added by the Marketplace
        # import flow, which is the WebUI path for them.
        "file": "market.yaml", "id": "market", "panel": "tools",
        "title": "Marketplace",
        "help": ("Cache, featured shelf and registry-mirror bounds for the Marketplace "
                 "page. The catalogue list itself is managed by the import flow."),
        "fields": [
            _sl("allow_hosts", "allowed hosts"),
            _i("cache_ttl", "catalogue cache TTL (s)", 0, 604800),
            _i("featured_limit", "featured items", 1, 100),
            _i("stale_days", "stale after (days)", 0, 3650),
            _i("registry_max", "registry servers imported (0 = all)", 0, 100000),
            _i("max_sync_pages", "sync page cap", 1, 100000),
            _i("remote_search_limit", "online search results", 1, 100),
        ],
    },
    {
        "file": "market_taxonomy.yaml", "id": "market_taxonomy", "panel": "tools",
        "title": "Marketplace categories",
        # 2026-12-17 (operator on a screenshot of this card: "i dont understand"):
        # the help said what a ROW is, never what the card is FOR. It also stayed in
        # a hover title, so the card showed bare inputs. The first sentence is now
        # rendered visibly on every card (see 12-settings.js) and names the job.
        "help": ("The shelves the Marketplace files an entry under: a marketplace row "
                 "is classified into the FIRST area whose keyword matches its text, "
                 "and into the fallback area when none does. One keyword per line; "
                 "an area with no keyword is skipped."),
        "fields": [
            _t("fallback", "fallback area",
               "the shelf used when no area keyword matches"),
            _f("areas", "areas", "rows", item_label="area", item=[
                _f("name", "area name", "text",
                   help="the shelf name shown in the Marketplace"),
                _f("keywords", "keywords — one per line", "strlist",
                   help="a row's text is matched against these; first match wins"),
            ]),
        ],
    },
    {
        # 2026-12-12 (operator: "numbers hardcoded, not config/WebUI selectable?
        # Wrong!"): the editor-context caps were module constants. They live in
        # `config/editor_context.yaml` now, this card edits the gitignored overlay,
        # and `agent/editorctx.cfg()` is hot (mtime-cached): the NEXT payload and the
        # NEXT turn already use the saved value, no restart.
        "file": "editor_context.yaml", "id": "editor_context", "panel": "harness",
        "title": "Editor context (thin clients)",
        "help": ("What a client editor (the VS Code extension, an IDE bridge) may hand "
                 "to the NEXT turn: the open file, cursor range, selected text and "
                 "diagnostics. One slot per session, memory only; the TTL retires a "
                 "selection no turn asked for. Every cap below is read when a payload "
                 "arrives, so a save applies at once."),
        "fields": [
            _f("ttl_secs", "live for (seconds)", "int", min=30, max=86400,
               help="After this, a stored editor view is ignored and dropped."),
            _f("max_selection_chars", "selection cap (chars)", "int",
               min=200, max=200000,
               help="A larger selection is cut and marked “…[truncated]”."),
            _f("max_diagnostics", "diagnostics per payload", "int", min=0, max=500,
               help="0 keeps the selection but carries no diagnostics."),
            _f("max_file_chars", "file path cap (chars)", "int", min=40, max=4000,
               help="A longer path is refused as a malformed client payload."),
            _f("max_message_chars", "diagnostic text cap (chars)", "int",
               min=40, max=2000,
               help="Per-diagnostic message length kept in the block."),
        ],
    },
    {
        "file": "hooks.yaml", "id": "hooks", "panel": "hooks",
        "title": "Lifecycle hooks",
        "help": ("Deterministic shell commands around every tool call. Exit 2 on "
                 "PreToolUse BLOCKS the call. Saved to a gitignored overlay, so the "
                 "shipped file and its examples stay intact (delete "
                 "the data home's hooks.overlay.yaml to revert)."),
        "fields": [
            _f("hooks", "hooks", "rows", item_label="hook", item=[
                _f("event", "event", "select",
                   options=["PreToolUse", "PostToolUse", "Stop"]),
                _f("matcher", "tool matcher (regex)", "text", placeholder="^shell$"),
                _f("command", "command", "text",
                   placeholder="printf '%s' \"$LONGRUN_TOOL\""),
                _f("timeout_secs", "timeout (s)", "int", min=1, max=3600),
                _f("block_on_fail", "block on failure", "bool"),
            ]),
        ],
    },
    {
        "file": "mcp_clients.yaml", "id": "mcp_env", "panel": "mcp",
        "title": "Env files · ${VAR} lookup",
        "help": ("Files loaded (KEY=VALUE) before ${VAR} expansion in MCP headers, e.g. "
                 "the repo's gitignored .env. The servers themselves are the list above."),
        "fields": [
            _f("env_files", "env files", "strlist",
               help="One path per line (e.g. .env — the repo's gitignored file)."),
        ],
    },
    # 2027-01-01 (battery reds d41e6865221b A1 + f523e771060d A1): `config/images.yaml`
    # and `config/docs.yaml` shipped with NO WebUI form, so an operator could only
    # edit turn-side image preparation and the doc-review contract by hand. Two
    # sections, one writer each, both saving to a sparse overlay so the shipped
    # comments stay intact.
    {
        "file": "images.yaml", "id": "images", "panel": "models",
        "title": "Turn-side image preparation",
        "help": ("Before an image rides a turn the harness scales its long side down "
                 "and re-encodes JPEG, so a screenshot is not sent byte for byte "
                 "(measured: ONE 1.2 MB screenshot cost 309 s / 29 rounds). The file "
                 "on disk is never touched, and any failure falls back to the "
                 "original bytes."),
        "fields": [
            _f("enabled", "prepare images before sending", "bool"),
            _i("max_side", "long side cap (px)", 64, 8192,
               "A bigger image is scaled down to this (never up), aspect kept."),
            _i("jpeg_quality", "JPEG quality (1-100)", 1, 100,
               "Quality of the re-encoded image."),
            _f("max_bytes", "attach cap (bytes)", "int", min=1048576,
               max=134217728,
               help="An image larger than this is not attached at all (the turn "
                    "says so instead of guessing)."),
            _f("tool", "scaler binary", "text",
               placeholder="ffmpeg",
               help="A system prerequisite (like ffmpeg for voice): missing means "
                    "the original bytes are sent."),
            _i("timeout_secs", "scaler timeout (s)", 1, 600,
               "A wedged scaler must not hold a turn hostage."),
        ],
    },
    {
        "file": "docs.yaml", "id": "doc_review", "panel": "harness",
        "title": "Document review (Doc Keeper)",
        "help": ("The doc-review contract: how many commits a document may fall "
                 "behind before a review is due, when the Doc Keeper round runs, "
                 "where its append-only register lives, and which paths the round "
                 "owns. A document's stamp may advance only against a register "
                 "entry, so these lists ARE the honesty of every stamp."),
        "fields": [
            _i("doc_review.threshold_commits", "drift threshold (commits)", 0, 10000,
               "Commits the code may advance past a document's last reviewed point "
               "before the review is due."),
            _f("doc_review.cron", "round schedule (cron)", "text",
               placeholder="30 4 * * *"),
            _f("doc_review.register", "review register path", "text",
               placeholder="docs/reviews.jsonl"),
            _f("doc_review.files", "reviewed perimeter", "list",
               help="Every document a reader acts on: each needs a register entry "
                    "for its stamp to advance."),
            _f("doc_review.generated", "machine-generated pages", "list",
               help="Rewritten from the tree by a generator: no human judgement, so "
                    "the stamp advances freely."),
            _f("doc_review.excluded", "excluded paths", "list",
               help="Path patterns the round never owns."),
        ],
    },
]

# Settings owned by a dedicated panel: file -> {path prefix: panel}.
# A leaf is covered when it is under one of these prefixes (or its exact path).
#
# 2026-12-05 (operator's rule: every value in a config file must be settable from the
# WebUI by hand): a prefix that names a **Settings ▸ <panel>** is a PROMISE, so it must be
# provable — either the schema above carries a field under that prefix (the panel renders
# it), or PANEL_PROOF below names the real control (an anchor that must exist in
# `webui/index.html`). `f523e771060d_settings_forms.py` enforces this, so a claim can never rot
# into a lie again: `tools.yaml ▸ context` was claimed for "Settings ▸ Harness" while the
# panel rendered NONE of its keys and the only way in was the raw YAML fallback.
# A prefix that is genuinely server-side is labelled `config/<file> (…)`, never a panel.
DEDICATED = {
    "routing.yaml": {
        "roles.subagent.model": "Settings ▸ Subagents",
        "roles.subagent.fallbacks": "Settings ▸ Subagents",
        # 2026-12-21: `difficulty_routing` ships OFF, is documented by the
        # comment block above the section in config/routing.yaml itself and
        # is read by model/routing.py; it has NO form on purpose — the raw
        # editor is Settings ▸ Config. A second form would be a second truth.
        "difficulty_routing": "config/routing.yaml (documented in the file; raw YAML in Settings ▸ Config)",
    },
    "tools.yaml": {
        "sandbox": "Settings ▸ Tools & approvals",
        "approvals": "Settings ▸ Tools & approvals",
        "runtime": "Settings ▸ Harness",
        # 2026-11-05: every context budget (offload threshold, preview size,
        # reference/role caps, prompt indexes, shell capture, fs.read default…)
        # — the operator ruled none of them may be a Python literal.
        # 2026-12-05: rendered by the two cards added above ("Turn budgets",
        # "Prompt and output caps") — the claim is now backed, and proven by v491.
        "context": "Settings ▸ Harness",
        # 2026-12-12: `shell`, `limits`, `loop_detection`, `evo`, `llm` and `telegram`
        # are now FORM SECTIONS below (raw-YAML-only was the measured gap), so they are
        # no longer claimed here — the audit proves their fields instead.
        # 2026-11-06: webhook intake limits — the Webhooks panel shows them and
        # the inlets themselves live in `<data home>/webhooks.json` (not config/).
        "webhooks": "Settings ▸ Webhooks",
        "verifier": "Settings ▸ Harness",
        "budget": "Settings ▸ Harness",
        "bestofn": "Settings ▸ Harness",
        "difficulty": "Settings ▸ Harness",
        # 2026-12-03: the skill MINER's knobs (mine/verify/promote thresholds). Renamed
        # from `selfevolve` so the miner is distinct from the `evolve` worktree tool.
        "skills_miner": "Settings ▸ Harness",
        # JAG-1: independent GOAL verification (acceptance + judge) — Harness panel.
        "goal_verify": "Settings ▸ Harness",
        # 2026-11-20: the post-turn completeness verifier — its own card in Models.
        "turn_verify": "Settings ▸ Models",
        "reasoning": "Settings ▸ Models",
        "tools": "Settings ▸ Tools & approvals",
        "version": "internal",
    },
    "providers.yaml": {"*": "Settings ▸ Models"},
    # gitignored user overlays written by those same panels
    "providers.local.yaml": {"*": "Settings ▸ Models"},
    "routing.local.yaml": {"*": "Settings ▸ Models"},
    "compaction.local.yaml": {"*": "Settings ▸ Compaction"},
    "embedding.yaml": {"*": "Settings ▸ Models"},
    # JAG-516: hand-maintained rate table for models the OpenRouter cache cannot
    # price (provider-direct APIs). Model METADATA, so it belongs to the Models
    # panel exactly like embedding.yaml — never to the generic Config form.
    "prices.yaml": {"*": "Settings ▸ Models"},
    "subagents.yaml": {"*": "Settings ▸ Subagents"},
    # daa8986e62f3: the `/plan` and `/spec` document area is four structural folder
    # names, so it has NO form on purpose — the live absolute paths are shown by
    # the composer's document bar (`GET /api/docs`, `plan/docs.config_view`) and
    # the raw editor is Settings ▸ Config. A second form would be a second truth.
    "documents.yaml": {"*": "the document bar (GET /api/docs) + Settings ▸ Config"},
    # 2026-12-26: the external-harness driver table — the per-binary argv shape
    # is an argv ARRAY (no simple control) and is read per call by
    # `harness/execution/external.py`; it is documented IN config/harness.yaml
    # (every driver) and the raw editor is Settings ▸ Config. A second form would
    # be a second truth.
    "harness.yaml": {"*": "config/harness.yaml (documented in the file) + Settings ▸ Config"},
    "mcp_clients.yaml": {"clients": "Settings ▸ MCP"},
    "index.yaml": {
        "embed_model": "Settings ▸ Models",
        "auto_index": "right rail ▸ Codebase",
        "custom_models": "Settings ▸ Models",
        "disabled_models": "Settings ▸ Models",
        "research_model": "Settings ▸ Models + Knowledge ▸ Research",
        "research_active": "Settings ▸ Models + Knowledge ▸ Research",
        # J168.2.4 / P3 (2026-12-26): the one-derived-index opt-in switches. They
        # are read live by `memory/indexcfg.py` and documented IN config/index.yaml
        # (the "ONE derived index" block); the raw editor is Settings ▸ Config —
        # deliberately no form, since the switch is OFF and drives no live behaviour.
        "single_index": "config/index.yaml (documented in the file) + Settings ▸ Config",
        "index_db": "config/index.yaml (documented in the file) + Settings ▸ Config",
        "legacy_quarantine": "config/index.yaml (documented in the file) + Settings ▸ Config",
    },
}

# Server-only config files and the section-wrap map — the SINGLE home
# for the config-coverage enumeration (2027-01-01, ratchet de-coupling).
# The settings-forms pins used to each carry a hand copy of these lists,
# so every new config leaf reddened two pins until a human re-typed the
# lists into them. A config file that is server-only BY DESIGN (never
# settable from the WebUI) is declared HERE, beside the settings
# machinery that owns the concept; the pins verify that this declaration
# stays coherent with the readers and the WebUI wiring.
SERVER_ONLY = {
    # a13b688a0617: the egress DESTINATION allowlist is documented IN the
    # config file it ships in (the comment block above `egress:`) and read
    # by the effect-state gate. Each record names the file where the
    # leaves ARE documented (doc + anchor proving it is really there)
    # and the module that reads them.
    "tools.yaml": {
        "doc": "config/tools.yaml",
        "anchor": "allow_hosts: []           -> OFF",
        "reader": "src/longrun/harness/effect_state.py",
    },
    "market.yaml": {
        "doc": "config/market.yaml",
        "anchor": "# How many `featured: true` items",
        "reader": "src/longrun/core/market.py",
    },
    # 2026-12-19 (spec points 4/3): file-only configs, one writer = the file.
    "docs.yaml": {
        "doc": "config/docs.yaml",
        "anchor": "# Documentation freshness",
        "reader": "scripts/arch_staleness.py",
    },
    "preship.yaml": {
        "doc": "config/preship.yaml",
        "anchor": "# Pre-ship gate config",
        "reader": "scripts/preship_gate.py",
    },
    "market_taxonomy.yaml": {
        "doc": "docs/ARCHITECTURE.md",
        "anchor": "config/market_taxonomy.yaml",
        "reader": "src/longrun/core/market_taxonomy.py",
    },
}
# Config files whose sections surface under a dotted prefix in the flat
# settings view: file -> prefix.
CONFIG_WRAP = {
    "compaction.yaml": "compaction.",
    "jobs.yaml": "jobs.",
}

# The PROOF behind every `Settings ▸ <panel>` promise in DEDICATED (2026-12-05).
# Either the schema above carries a field under the prefix (the panel renders it, nothing
# to declare here) or the pair below names the CONTROL, as a literal that MUST exist in
# `webui/index.html`. `f523e771060d_settings_forms.py` fails on a promise with no proof and on a
# proof whose anchor is gone, so neither the claim nor the control can rot silently.
PANEL_PROOF = {
    ("routing.yaml", "roles.subagent.model"): 'id="subModel"',
    ("routing.yaml", "roles.subagent.fallbacks"): 'id="subModel"',
    ("index.yaml", "embed_model"): "Embedding · knowledge index",
    ("index.yaml", "auto_index"): 'data-call="cbBuild"',
    ("index.yaml", "custom_models"): 'data-call="emAddModel"',
    ("index.yaml", "disabled_models"): 'data-call="emAddModel"',
    ("index.yaml", "research_model"): "Deep-search model · web → notebook",
    ("index.yaml", "research_active"): "Deep-search model · web → notebook",
    ("mcp_clients.yaml", "clients"): 'data-call="reloadMcp"',
    ("tools.yaml", "approvals"): 'id="apOutside"',
    ("tools.yaml", "sandbox"): 'id="sbxSave"',
    ("tools.yaml", "runtime"): 'data-call="saveRuntime"',
    ("tools.yaml", "webhooks"): 'data-call="saveWebhook"',
    ("tools.yaml", "verifier"): 'data-call="saveVerifier"',
    ("tools.yaml", "budget"): 'data-call="saveBudget"',
    ("tools.yaml", "bestofn"): 'data-call="saveBestofn"',
    ("tools.yaml", "difficulty"): 'data-call="saveDifficulty"',
    ("tools.yaml", "goal_verify"): 'data-call="saveGoalVerify"',
    ("tools.yaml", "skills_miner"): 'data-call="saveSelfevolve"',
    ("tools.yaml", "tools"): "tool: b.dataset.tool, enabled",
    ("tools.yaml", "turn_verify"): "Turn verifier · independent",
    ("tools.yaml", "reasoning"): "Thinking effort",
    # `tools.yaml ▸ context` needs NO entry: the "Turn budgets" and "Prompt and output
    # caps" sections above carry a field for all 24 of its keys.
}

_FILE_SECTIONS = {s["file"]: s for s in SECTIONS}

# JAG-2.5: the human name of every Settings panel that can own a config section.
# ONE declaration: the WebUI's SETTINGS_CATS labels match these, and the diagnostics
# report names the panel the operator must open to fix an invalid setting.
PANEL_LABELS = {
    "appearance": "Appearance", "keys": "Keys", "models": "Models",
    "subagents": "Subagents", "tools": "Tools & approvals", "sandbox": "Sandbox",
    "mcp": "MCP", "skills": "Skills", "rules": "Rules", "knowledge": "Knowledge",
    "compaction": "Compaction", "hooks": "Hooks", "webhooks": "Webhooks",
    "channels": "Channels",
    "harness": "Harness",
    "config": "Config files", "improvement": "Improvements",
    "diagnostics": "Diagnostics", "info": "Info",
}


# ---------------------------------------------------------------- helpers ----
def get_path(doc, path):
    """Value at a dotted path (None when absent)."""
    cur = doc
    for key in str(path or "").split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def set_path(doc, path, value):
    """Set a dotted path, creating intermediate mappings."""
    keys = str(path or "").split(".")
    cur = doc
    for key in keys[:-1]:
        nxt = cur.get(key)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[key] = nxt
        cur = nxt
    cur[keys[-1]] = value


def coerce(field, raw):
    """Validate/convert one wire value for `field`. Raises ValueError."""
    t = field.get("type")
    label = field.get("label") or field.get("path")
    if t == "bool":
        return bool(raw)
    if t == "int":
        try:
            n = int(raw)
        except (TypeError, ValueError):
            raise ValueError("%s must be an integer" % label)
        lo, hi = field.get("min"), field.get("max")
        if lo is not None and n < lo:
            raise ValueError("%s must be >= %s" % (label, lo))
        if hi is not None and n > hi:
            raise ValueError("%s must be <= %s" % (label, hi))
        return n
    if t == "float":
        try:
            n = float(raw)
        except (TypeError, ValueError):
            raise ValueError("%s must be a number" % label)
        lo, hi = field.get("min"), field.get("max")
        if lo is not None and n < lo:
            raise ValueError("%s must be >= %s" % (label, lo))
        if hi is not None and n > hi:
            raise ValueError("%s must be <= %s" % (label, hi))
        return n
    if t == "select":
        v = str(raw if raw is not None else "").strip()
        # An option is a value string OR a [value, label] pair — the pair lets a picker
        # STORE a machine id while SHOWING a human name (e.g. a voice pack id next to its
        # readable label). Validate against the VALUE (index 0) so the enum stays honest.
        opts = [str((o[0] if o else "") if isinstance(o, (list, tuple)) else o)
                for o in (field.get("options") or [])]
        if opts and v not in opts:
            raise ValueError("%s must be one of %s" % (label, ", ".join(opts)))
        return v
    if t == "strlist":
        if isinstance(raw, str):
            raw = raw.replace(",", "\n").splitlines()
        if not isinstance(raw, list):
            raise ValueError("%s must be a list" % label)
        out, seen = [], set()
        for item in raw:
            s = str(item or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s[:500])
        if len(out) > 500:
            raise ValueError("%s: too many entries (max 500)" % label)
        return out
    if t == "rows":
        if not isinstance(raw, list):
            raise ValueError("%s must be a list" % label)
        if len(raw) > 200:
            raise ValueError("%s: too many rows (max 200)" % label)
        items = field.get("item") or []
        out = []
        for r in raw:
            if not isinstance(r, dict):
                raise ValueError("%s: each row must be an object" % label)
            row = {}
            for sub in items:
                key = sub["path"]
                row[key] = coerce(sub, r.get(key))
            out.append(row)
        return out
    # text / textarea
    s = "" if raw is None else str(raw)
    limit = int(field.get("max_chars") or (200000 if t == "textarea" else 4000))
    return s[:limit]


def _routingsections():
    """Expose role routing without duplicating the Subagents model controls."""
    try:
        from longrun.model import routing
        cfg = routing.load_config()
    except Exception:  # noqa: BLE001 — the form must still render
        cfg = {}
    roles = cfg.get("roles") if isinstance(cfg.get("roles"), dict) else {}
    # 2027-01-01 (battery reds d41e6865221b + f523e771060d): the form enumerated
    # ONLY the LIVE roles. `routing.load_config()` is layered over
    # `config/routing.local.yaml` when that file exists (a gitignored leftover
    # shadows the SHIPPED routing.yaml), so a role the shipped file declares
    # (`vision`) vanished from the form while the pin still walks the file's
    # leaves. Union the shipped roles in: the form must offer every role the
    # config DECLARES, whether or not a local overlay shadows it.
    _role_names = dict(roles)
    try:
        import yaml as _yaml
        with open(os.path.join(CONFIG_DIR, "routing.yaml"), encoding="utf-8") as _fh:
            _shipped = (_yaml.safe_load(_fh) or {}).get("roles") or {}
        for _n, _spec in _shipped.items():
            _role_names.setdefault(_n, _spec)
    except Exception:  # noqa: BLE001 — a missing shipped file leaves the live roles
        pass
    roles = _role_names
    fields = []
    for name, spec in roles.items():
        if name != "subagent":
            fields.append(_f("roles.%s.model" % name, "%s · model" % name, "text",
                             placeholder="openrouter:vendor/model"))
        fields.append(_f("roles.%s.pattern" % name, "%s · pattern" % name, "text",
                         help="Local roster substring (chat/agent only)."))
        if name != "subagent":
            fields.append(_f("roles.%s.fallbacks" % name, "%s · fallbacks" % name,
                             "strlist"))
    fields.append(_f("default_fallbacks", "global fallbacks", "strlist"))
    # I-2: a closed quota window must be visible (and switchable) where the models
    # are, not only in the file.
    fields.append(_f("quota_cooldown", "quota cooldown", "bool",
                     help="Remember a provider 429 per model for its retry window and "
                          "put that model LAST in the fallback chain until it expires. "
                          "Off = every new turn retries the exhausted model first."))
    # 2026-12-11 (100% WebUI<->config sync): the cost lock is operator money, so
    # it is a panel field — not raw-YAML-only. Saved through the same overlay
    # as every other routing key, so it survives restarts and git ops.
    fields.append(_f("allowed_models", "cost lock · allowed models", "strlist",
                     help="Only these `provider:model` refs may spend money (empty = "
                          "no restriction; local/unresolved refs never count). "
                          "Enforced where a model is chosen and where a call is sent."))
    # 2026-12-21: the DECISION role row above (roles.decision.model) selects
    # the decision-model source; these two fields are its parameters — the
    # same file, the same writer (routing.save_config), so the panel and
    # the live file can never hold different values.
    fields.append(_f("decision.enabled", "decision · enabled", "bool",
                     help="Master switch for BOTH shadow scorers (tier choice "
                          "and after-stage support). The scorers only ever "
                          "log — they never influence a call."))
    fields.append(_f("decision.jevlike_path", "decision · jevlike path", "text",
                     wide=True,
                     help="Local jevlike code clone a `jevlike:<checkpoint>` "
                          "decision source loads from (Settings ▸ Models "
                          "carries the same value)."))
    sec = dict(_FILE_SECTIONS["routing.yaml"])
    sec["fields"] = fields
    # 2026-12-16 (operator): the Models panel carries ONE list (the generated
    # pickers); this generic table is the backup surface and renders in the
    # Config panel instead, so the Models page never shows two model lists.
    sec["panel"] = "config"
    return [sec]


def _voicesections():
    """The Voice section: how the microphone is transcribed AND how replies are spoken.

    Two live menus, each from ONE source: the whisper model from `voice.whisper_models()`
    (only the weights this machine can load) and the reply voice from
    `tts_voices.list_voices()` (only the packs installed on disk). A choice the machine
    cannot honour is never offered — it would save cleanly and error on the next use.
    """
    # ONLY the weights really installed in this machine's whisper cache are offered:
    # an option the machine cannot load would save cleanly and error on the next
    # utterance. A failed inventory leaves the safe single choice (auto).
    opts = [""]
    try:
        from longrun.util import voice as _voice
        opts += [m["name"] for m in _voice.whisper_models()]
    except Exception:  # noqa: BLE001 — the form must still render
        pass
    # Reply voice: value = the pack ID synthesis needs, label = its human name, so the
    # operator picks "Dii (it_IT, high)" and the saved value stays the loadable id.
    voice_opts = [["", "auto (match the reply's language)"]]
    try:
        from longrun.util import tts_voices as _tv
        voice_opts += [[v["id"], v["label"]] for v in _tv.list_voices().get("voices", [])]
    except Exception:  # noqa: BLE001 — a broken catalogue must not stop the form
        pass
    fields = [
        _f("model", "whisper model", "select", options=opts,
           help="Empty = auto: large-v3-turbo on a CUDA GPU, small on CPU. A model "
                "whose weights are not in the whisper cache cannot be chosen here."),
        _f("device", "device", "select", options=["auto", "cuda", "cpu"],
           help="auto asks the GPU for free memory before loading and drops to CPU "
                "(with the CPU-sized model) when the weights do not fit."),
        _f("reply_voice", "reply voice", "select", options=voice_opts,
           help="The voice that SPEAKS replies when 'speak replies' is on. Empty = "
                "auto: picks by the reply's language (Italian reply -> an Italian pack). "
                "Only the packs installed on disk are listed. Used by the piper engine; "
                "an explicit pick here also wins over 'auto' engine selection."),
        # 2026-12-19 (operator: "use coqui"): the reply ENGINE and the Coqui XTTS keys.
        # `xtts_python` is the interpreter that owns the coqui-tts package (there is no
        # XTTS CLI, so it cannot be derived) — the honest way to onboard it without
        # baking a machine path into the repo. An engine that is not installed falls
        # back to the other one, so these keys can never silence a reply.
        _f("tts_engine", "reply engine", "select", options=["auto", "xtts", "piper"],
           help="Which engine SPEAKS replies. auto (default) prefers Coqui XTTS v2 when "
                "it is onboarded, else the piper pack; piper/xtts force one. An engine "
                "that is not installed falls back to the other."),
        _f("xtts_python", "XTTS python (Coqui venv)", "text",
           help="Path to the python whose environment owns the coqui-tts package "
                "(…/bin/python). Needed only for the XTTS engine; empty = no Coqui "
                "here. LONGRUN_XTTS_PY in the service environment overrides this."),
        _f("xtts_speaker", "XTTS speaker", "text",
           help="A built-in XTTS speaker name (e.g. Ana Florence). Empty = the model's "
                "own first speaker. Ignored when a reference clip is set."),
        _f("xtts_ref_wav", "XTTS reference clip (voice clone)", "text",
           help="Absolute path to a ~6-second wav to clone. When set, replies speak in "
                "that voice and win over the built-in speaker. Empty = no cloning."),
    ]
    sec = dict(_FILE_SECTIONS["voice.yaml"])
    sec["fields"] = fields
    return [sec]


def sections():
    out = []
    for s in SECTIONS:
        if s["id"] == "routing":
            out.extend(_routingsections())
        elif s["id"] == "voice":
            out.extend(_voicesections())
        else:
            out.append(s)
    return out


def effective(name):
    """The REAL values the harness is using for `name` (defaults included)."""
    if name == "images.yaml":
        from longrun.model import imageprep
        return imageprep.cfg()
    if name == "docs.yaml":
        # the doc-review contract as the checker reads it (overlay merged over the
        # shipped file), so the form shows the LIVE values, never the file only.
        from longrun.core import docreview
        # the RAW block: the field paths are doc_review.* of the FILE, so the
        # form must read the document, not the checker's flattened verdict.
        docs = docreview.raw_config(paths.REPO_ROOT)
        return {"doc_review": docs}
    if name == "index.yaml":
        from longrun.memory import indexcfg
        return indexcfg.load_config()
    if name == "compaction.yaml":
        from longrun.model import compaction_config
        # `load()` already returns the UNWRAPPED policy (trigger/target/
        # keep_recent/summarizer) — the schema paths are relative to it.
        return compaction_config.load()
    if name == "devices.yaml":
        from longrun.tools import devices as devices_mod
        return devices_mod.load_config()
    if name == "jobs.yaml":
        # 1ff7d486083f: same contract as compaction — the form edits the UNWRAPPED job
        # policy, and jobs.config() already merges the shipped file + overlay.
        from longrun.orchestrate import jobs as jobs_mod
        return jobs_mod.config()
    if name == "scheduler.yaml":
        # gap P3: the scheduler owns its merge (shipped <- scheduler.local.yaml),
        # so the form shows the values the tick loop will actually use.
        from longrun.core import scheduler
        return scheduler.load_config()
    if name == "routing.yaml":
        from longrun.model import routing
        return routing.load_config()
    if name == "cascade.yaml":
        from longrun.harness import model_cascade
        return model_cascade.load()
    if name == "decisions.yaml":
        from longrun.model import decision
        return decision.load_config()
    if name == "trace_policy.yaml":
        from longrun.agent import trace_policy
        return trace_policy.load() or {}
    if name == "hooks.yaml":
        from longrun.tools import hooks
        return {"hooks": hooks.load(reload=True)}
    if name == "mcp_clients.yaml":
        from longrun.interop import mcp_client
        return mcp_client.load_doc()
    if name == "voice.yaml":
        # The transcription model owns its own merge (shipped file <- sparse overlay),
        # mtime-cached: the form shows what the next utterance will really load.
        from longrun.util import voice
        return voice.stt_config(reload=True)
    if name == "rerank.yaml":
        # The retrieval re-ranker owns its merge (file <- sparse overlay), so the
        # form shows what the harness actually uses, not just the shipped file.
        from longrun.model import rerank
        return rerank.cfg(reload=True)
    if name == "tools.yaml":
        # 63f858f3f44e: the answer-cache card. The merged config IS what the harness uses
        # (shipped file <- sparse overlay), so the form shows the live value.
        from longrun.tools import registry
        return registry.load_config()
    if name == "editor_context.yaml":
        # The editor-context caps: the loader already merges shipped + overlay, so the
        # form shows what the next payload will actually use.
        from longrun.agent import editorctx
        return editorctx.cfg()
    if name == "market.yaml":
        from longrun.core import market
        return market.config_view()
    if name == "market_taxonomy.yaml":
        from longrun.core import market_taxonomy
        return market_taxonomy.view()
    raise ValueError("no structured form for %s" % name)


def approval_policy():
    """The LIVE approval switches, defaults included — the block `view()` cannot carry.

    2026-12-07 (operator: "allow_nucleous_write e promote sono gia' checkati, non puoi
    vedere lo stato dei checkboxes con i tool built-in? se e' cosi' FIXA subito"):
    `webui.inspect` answered with the FORM DESCRIPTORS only, so an agent could not read
    the state of a checkbox it is required to respect. `approvals` has no generic form
    (the WebUI renders it as a hand-written card, `#apNucleousUnlock` etc.), which is
    exactly why `view()` skipped it — and reading `config/tools.yaml` instead answers
    with the SHIPPED default, not the value in force (`allow_nucleous_write` shipped
    false, live true, because the overlay wins). This returns the effective values with
    the same precedence the gate itself uses, so an agent stops guessing.
    """
    try:
        from longrun.tools.registry import section_config
        live = section_config("approvals", {}) or {}
    except Exception:  # noqa: BLE001 — a config hiccup must not hide the whole view
        live = {}
    out = dict(live)
    for k, v in APPROVAL_DEFAULTS.items():
        out.setdefault(k, v)
    return out


APPROVAL_DEFAULTS = {
    "mode": "required",
    "timeout_secs": 300,
    "outside_workspace": "required",
    "allow_nucleous_write": False,
    "allow_matrix_promote": False,
    # 2026-12-13: the two switches the approvals panel owns but this map lacked —
    # agents/reports never saw them unset and guessed the shipped default.
    "auto_implement_documents": False,
    "matrix_enabled": True,   # the gate default (matrix.py is_enabled)
}


def view():
    """Everything the Settings ▸ Config forms render: sections + live values."""
    out = []
    for sec in sections():
        doc = effective(sec["file"])
        out.append({
            "file": sec["file"], "id": sec["id"], "title": sec["title"],
            "panel": sec.get("panel", ""),   # JAG-499b: the Settings panel that owns it
            "files": (["config/" + sec["file"]] +
                      (["config/compaction.local.yaml"]
                       if sec["file"] == "compaction.yaml" and
                       os.path.isfile(_compaction_overlay())
                       else [])),
            "help": sec.get("help", ""),
            "fields": sec["fields"],
            "values": {f["path"]: get_path(doc, f["path"]) for f in sec["fields"]},
        })
    # 2026-12-07: the approval BLOCK has no generic form, so it never appeared in
    # `sections` and an agent could not see a single switch. It rides here, next to the
    # forms, because it is the one state every automation decision depends on.
    return {"ok": True, "sections": out, "dedicated": DEDICATED,
            "approvals": approval_policy(),
            "files": sorted({s["file"] for s in out} | set(DEDICATED))}


def _compaction_overlay():
    """The live compaction overlay path — the loader owns it, never a second copy."""
    from longrun.model import compaction_config
    return compaction_config.local_path()


def _write_overlay(path, doc):
    """Atomic YAML overlay write (gitignored; previous version kept at `.bak`)."""
    from longrun.util.fswrite import write_text
    write_text(path, dataio.dump_yaml(doc or {}), bak=True)


def _save(name, clean):
    """Persist validated values through the owning module (no base rewrite)."""
    if name == "index.yaml":
        from longrun.memory import indexcfg
        indexcfg.save_config(clean)
    elif name == "compaction.yaml":
        from longrun.model import compaction_config
        patch = {}
        top = {}
        for path, val in clean.items():
            if path.startswith("summarizer."):
                patch.setdefault("summarizer", {})[path.split(".", 1)[1]] = val
            elif path not in ("trigger_pct", "target_pct", "keep_recent"):
                # 2026-12-11: EVERY other top-level key (today `overflow_note`)
                # rides along — dropping it made the form say "saved" while the
                # value never landed (the exact "changed but not saved" report).
                top[path] = val
        compaction_config.save(trigger_pct=clean.get("trigger_pct"),
                               target_pct=clean.get("target_pct"),
                               keep_recent=clean.get("keep_recent"),
                               patch=patch, top_patch=top)
    elif name == "routing.yaml":
        from longrun.model import routing
        cur = routing.load_config()
        for path, val in clean.items():
            set_path(cur, path, val)
        routing.save_config(cur)
    elif name == "cascade.yaml":
        # The form edits the nested policy (`escalate.failure_streak` -> escalate:),
        # and the module owns the overlay write so there is one reader of its shape.
        from longrun.harness import model_cascade
        doc = {}
        for path, val in clean.items():
            set_path(doc, path, val)
        model_cascade.save(doc)
    elif name == "hooks.yaml":
        _write_overlay(HOOKS_OVERLAY, {"hooks": clean.get("hooks") or []})
        from longrun.tools import hooks
        hooks.load(reload=True)
    elif name == "decisions.yaml":
        _write_overlay(DECISIONS_OVERLAY, clean)
        from longrun.model import decision
        decision.load_config()          # the overlay mtime is part of its cache key
    elif name == "trace_policy.yaml":
        _write_overlay(TRACE_OVERLAY, clean)
        from longrun.agent import trace_policy
        trace_policy.load()             # the overlay stat is part of its cache key
    elif name == "jobs.yaml":
        # 1ff7d486083f: team-job policy lives in a gitignored overlay; jobs.config()
        # merges the shipped file with it on every read (hot, no restart).
        # Dotted form paths (handoff.max_hops) nest via set_path so the overlay
        # lands as jobs.handoff.max_hops, the shape handoff_policy_config reads.
        _doc = {}
        for _p, _v in clean.items():
            set_path(_doc, _p, _v)
        _write_overlay(JOBS_OVERLAY, {"jobs": _doc})
    elif name == "scheduler.yaml":
        # gap P3: sparse overlay beside the shipped file (its comments stay),
        # merged so one save never drops another key, then the scheduler
        # re-reads — mtime-cached, no restart.
        prev = dataio.read_yaml(SCHEDULER_OVERLAY) or {}
        merged = dict(prev)
        merged.update(clean)
        _write_overlay(SCHEDULER_OVERLAY, merged)
        from longrun.core import scheduler
        scheduler.reload()
    elif name == "devices.yaml":
        # gap P5: sparse overlay beside the shipped file, merged like the
        # scheduler's; tools/devices.load_config() re-reads on every call.
        prev = dataio.read_yaml(DEVICES_OVERLAY) or {}
        merged = dict(prev)
        merged.update(clean)
        _write_overlay(DEVICES_OVERLAY, merged)
    elif name == "mcp_clients.yaml":
        from longrun.interop import mcp_client
        doc = mcp_client.load_local_doc()
        doc["env_files"] = clean.get("env_files") or []
        mcp_client.save_local_doc(doc)
        try:
            mcp_client.reload()
        except Exception:  # noqa: BLE001 — the file is already written
            pass
    elif name == "voice.yaml":
        # Sparse overlay beside the shipped file (its comments stay), merged so one
        # save never drops another key; voice.stt_config is mtime-cached, so the next
        # transcription already uses the value.
        from longrun.util import voice
        prev = dataio.read_yaml(voice.STT_OVERLAY_PATH) or {}
        merged = dict(prev)
        merged.update(clean)
        _write_overlay(voice.STT_OVERLAY_PATH, merged)
        voice.stt_config(reload=True)
    elif name == "rerank.yaml":
        # Sparse overlay: config/rerank.yaml keeps its documentation comments.
        # 2026-11-05: a save may carry ONE key (the live model picker writes only
        # `model`), so the overlay is MERGED, never replaced — replacing it would
        # silently drop the keys the writer does not own (`top_n`, `candidates`…).
        prev = dataio.read_yaml(RERANK_OVERLAY) or {}
        merged = dict(prev)
        merged.update(clean)
        _write_overlay(RERANK_OVERLAY, merged)
        from longrun.model import rerank
        rerank.cfg(reload=True)
    elif name == "editor_context.yaml":
        # 2026-12-12: the editor-context caps. Sparse overlay next to the shipped
        # file (the comments stay), merged so one card never drops another key, then
        # the owning module re-reads — the loader is mtime-cached, no restart.
        prev = dataio.read_yaml(EDITOR_OVERLAY) or {}
        merged = dict(prev)
        merged.update(clean)
        _write_overlay(EDITOR_OVERLAY, merged)
        from longrun.agent import editorctx
        editorctx.cfg(reload=True)
    elif name == "market.yaml":
        # 2026-12-12: the Marketplace knobs. Sparse overlay beside the shipped file;
        # the reader memoises on BOTH mtimes, so the next read is the new value.
        prev = dataio.read_yaml(MARKET_OVERLAY) or {}
        merged = dict(prev)
        merged.update(clean)
        _write_overlay(MARKET_OVERLAY, merged)
        from longrun.core import market
        market.reload()
    elif name == "images.yaml":
        # Sparse overlay in the DATA home (`images.overlay.yaml`, unlike the
        # config/ sidecars) — imageprep.cfg reads base <- overlay and is
        # mtime-cached, so the NEXT turn already prepares with the new values.
        prev = dataio.read_yaml(IMAGE_OVERLAY) or {}
        if not isinstance(prev, dict):  # a corrupt overlay must not break a save
            prev = {}
        merged = dict(prev)
        merged.update(clean)
        _write_overlay(IMAGE_OVERLAY, merged)
        from longrun.model import imageprep
        imageprep.cfg(reload=True)
    elif name == "docs.yaml":
        # 2027-01-01: the doc-review contract. Nested (doc_review.*), so build the
        # overlay document with set_path and merge it over the previous one — the
        # shipped file keeps its comments, and docreview.load_config reads the
        # overlay merged over config/docs.yaml on every call.
        from longrun.core import docreview
        _ov = docreview.docs_overlay_path(paths.REPO_ROOT)
        prev = dataio.read_yaml(_ov) or {}
        if not isinstance(prev, dict):  # a corrupt overlay must not break a save
            prev = {}
        merged = dict(prev)
        doc = {}
        for path, val in clean.items():
            set_path(doc, path, val)
        for k, v in doc.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k] = dict(merged[k], **v)
            else:
                merged[k] = v
        _write_overlay(_ov, merged)
    elif name == "market_taxonomy.yaml":
        prev = dataio.read_yaml(TAXONOMY_OVERLAY) or {}
        merged = dict(prev)
        merged.update(clean)
        _write_overlay(TAXONOMY_OVERLAY, merged)
        from longrun.core import market_taxonomy
        market_taxonomy.reload()
    elif name == "tools.yaml":
        # 63f858f3f44e: the answer-cache card. Merge into the SAME sparse overlay the
        # Tools/Harness panels write — never the shipped file — then reload, so the
        # toggle is LIVE with no restart (one writer, one truth).
        import copy as _copy
        from longrun.tools import registry
        cfg = _copy.deepcopy(registry.load_config())
        for path, val in clean.items():
            set_path(cfg, path, val)
        registry.save_config(cfg)
    else:
        raise ValueError("no writer for %s" % name)
    # 2026-12-08 (operator: "dopo save ... subito deve essere attivo ... vale per
    # ogni cosa in settings"): a write is not "persisted until restart". The ONE
    # post-write hook re-reads the owning module(s) — including the import-time caps
    # `context_limits.refresh` re-binds — so the NEXT turn already uses the new value.
    from longrun.core import configfiles as _configfiles
    _configfiles.refresh(name)
    return effective(name)


def update(body):
    """Apply one section's values. ``{file, values}`` -> ``{ok, ...}``."""
    body = body or {}
    name = str(body.get("file") or "").strip()
    values = body.get("values")
    if not isinstance(values, dict) or not values:
        return {"ok": False, "error": "values must be a non-empty object"}
    secs = [s for s in sections() if s["file"] == name]
    if not secs:
        return {"ok": False, "error": "no structured form for %r" % name}
    # One FILE may carry more than one form section (tools.yaml: Answer cache +
    # Output language). The values are validated against the UNION of that file's
    # field paths — `_save` keys on the file, so a section boundary is UI-only.
    fields = {f["path"]: f for s in secs for f in s["fields"]}
    unknown = sorted(set(values) - set(fields))
    if unknown:
        return {"ok": False, "error": "unknown setting(s): %s" % ", ".join(unknown)}
    clean = {}
    try:
        for path, raw in values.items():
            clean[path] = coerce(fields[path], raw)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    try:
        doc = _save(name, clean)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    files = ["config/" + name]
    if name == "compaction.yaml":
        from longrun.model import compaction_config
        if os.path.isfile(compaction_config.local_path()):
            files.append("config/compaction.local.yaml")
    if name == "scheduler.yaml" and os.path.isfile(SCHEDULER_OVERLAY):
        files.append("config/scheduler.local.yaml")
    if name == "devices.yaml" and os.path.isfile(DEVICES_OVERLAY):
        files.append("config/devices.local.yaml")
    return {"ok": True, "file": name,
            "files": files,
            "values": {p: get_path(doc, p) for p in clean}}

"""Independent, secret-safe diagnostics for user-owned Longrun settings."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

from longrun.util.paths import DATA_DIR, REPO_ROOT

log = logging.getLogger("longrun.diagnostics")

_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
_SAFE_REF = re.compile(r"^[A-Za-z0-9._:/~+-]{1,180}$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,96}$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
_RUNTIME_MESSAGES = {
    "provider.auth_rejected": (
        "error", "Provider rejected credentials",
        "The provider rejected its API key. Check the selected provider key in Settings → Keys.",
        "keys",
    ),
    "provider.model_not_found": (
        "error", "Model or endpoint not found",
        "The provider could not find this model or endpoint. Check its URL and model ID in Settings → Models.",
        "models",
    ),
    "provider.request_rejected": (
        "error", "Provider rejected the model request",
        "The provider rejected this request. Check its model ID and supported settings in Settings → Models.",
        "models",
    ),
    "provider.rate_limited": (
        "warning", "Provider limit reached",
        "The provider rejected this request because of a rate or usage limit. Check the provider account.",
        "models",
    ),
    # 9c4e5e05c684: a VALID key whose spending limit is reached answers 402 (or 403 with a
    # "key limit exceeded" body). Reporting that as "the key was rejected" sent the
    # operator to re-enter a key that was never wrong.
    "provider.quota_exhausted": (
        "error", "Provider credit or key limit exhausted",
        "The provider accepted the key but this key has no credit left (or its spending limit is reached). "
        "Top up the account or raise the key's limit in the provider dashboard, then retry.",
        "keys",
    ),
    # A 403 is "authorised but forbidden" (region, account policy, model access),
    # not an authentication failure: 401 is the credential error.
    "provider.request_forbidden": (
        "error", "Provider refused the request",
        "The provider refused this request (permissions, region or account policy). "
        "This is not a key problem; check the provider account and model access in Settings → Models.",
        "models",
    ),
    "provider.unreachable": (
        "error", "Provider is unreachable",
        "Longrun could not reach the configured provider. Check its URL and network connection in Settings → Models.",
        "models",
    ),
    "provider.unavailable": (
        "error", "Provider is temporarily unavailable",
        "The model provider returned a server error. Check the provider status before retrying.",
        "models",
    ),
    "provider.request_failed": (
        "error", "Model request failed",
        "The model request failed. Review its provider and model settings before retrying.",
        "models",
    ),
}


def _safe_label(value: object, fallback: str = "configuration") -> str:
    """Reduce an untrusted label to a harmless basename or identifier."""
    raw = str(value or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if raw and len(raw) <= 120 and not any(ord(char) < 32 for char in raw):
        return raw
    return fallback


def _safe_ref(value: object) -> str | None:
    """Keep model references useful without rendering arbitrary URLs or secrets."""
    raw = str(value or "").strip()
    return raw if _SAFE_REF.fullmatch(raw) else None


def _safe_session(value: object) -> str | None:
    """Return a bounded session id only when it has the normal identifier shape."""
    raw = str(value or "").strip()
    return raw if _SAFE_ID.fullmatch(raw) else None


def _issue(code: str, severity: str, title: str, message: str,
           source: str, action: str | None = None, scope: str = "global",
           session: str | None = None, model: str | None = None,
           occurred_at: float | None = None, file: str | None = None,
           field: str | None = None, panel: str | None = None) -> dict:
    """Create the stable, safe issue shape used by API and WebUI.

    JAG-2.5: `file`/`field`/`panel` carry the ISOLATION of one issue — WHICH file,
    WHICH control and WHICH Settings panel own it. Without them every invalid value
    produced the same generic sentence and two issues were indistinguishable (live
    complaint, 2026-10-22).
    """
    out = {
        "code": code,
        "severity": severity,
        "scope": scope,
        "title": title,
        "message": message,
        "source": _safe_label(source),
    }
    if action in ("keys", "models", "config", "rules"):
        out["action"] = action
    safe_session = _safe_session(session)
    safe_model = _safe_ref(model)
    if safe_session:
        out["session"] = safe_session
    if safe_model:
        out["model"] = safe_model
    if file:
        out["file"] = _safe_label(file)
    if field:
        out["field"] = _safe_label(field)
    if panel and panel in ("keys", "models", "subagents", "orchestrate", "tools",
                           "permissions", "sandbox", "mcp", "connectors",
                           "channels", "commands", "skills", "rules",
                           "knowledge", "compaction", "improvement", "hooks",
                           "webhooks", "harness", "config", "market", "data",
                           "appearance", "diagnostics", "info"):
        out["panel"] = panel
    if occurred_at is not None:
        try:
            out["occurred_at"] = float(occurred_at)
        except (TypeError, ValueError):
            pass
    return out


def validate_config_sources(sources: list[dict]) -> list[dict]:
    """Report malformed config files independently without returning file contents.

    A missing YAML parser is NOT a malformed file: when PyYAML is absent in
    the interpreter running diagnostics, every YAML file used to be libeled
    ``config.invalid`` (measured live, 2026-12-15: 24 false errors under the
    repo ``.venv``, whose interpreter has no PyYAML, for files that parse
    fine under the system interpreter). That case now yields ONE
    ``config.parser_missing`` issue naming the real cause, and no file is
    judged at all.
    """
    issues = []
    try:
        import yaml
    except ImportError:
        yaml = None
    parser_issue_reported = False
    for source in sources or []:
        if not isinstance(source, dict):
            continue
        label = _safe_label(source.get("name") or source.get("path"))
        path = source.get("path")
        if not isinstance(path, str) or not path:
            continue
        if not os.path.isfile(path):
            if source.get("required"):
                issues.append(_issue(
                    "config.missing", "error", "Required config file is missing",
                    "Restore this config file or review the installation.",
                    label, action="config"))
            continue
        try:
            with open(path, "r", encoding="utf-8") as stream:
                text = stream.read()
            fmt = str(source.get("format") or "").lower()
            if fmt == "json" or path.lower().endswith(".json"):
                parsed = json.loads(text or "{}")
            elif yaml is None:
                if not parser_issue_reported:
                    parser_issue_reported = True
                    issues.append(_issue(
                        "config.parser_missing", "error",
                        "YAML parser is not available",
                        "PyYAML is not installed in the interpreter running "
                        "diagnostics, so YAML config files cannot be checked. "
                        "Install PyYAML (requirements.txt) or run diagnostics "
                        "with the system interpreter. No config file was "
                        "judged invalid.", label, action="config"))
                continue
            else:
                parsed = yaml.safe_load(text)
            if parsed is None:
                parsed = {}
            if not isinstance(parsed, dict):
                raise ValueError("top level is not a mapping")
        except Exception:  # noqa: BLE001 — one bad file must not stop other checks
            issues.append(_issue(
                "config.invalid", "error", "Config file cannot be read",
                "This file is invalid or unreadable. Open Config files to review or restore it.",
                label, action="config"))
    return issues


def _setting_reason(field: dict, value) -> str:
    """WHY `value` is not usable for `field` — "" when it is fine (JAG-2.5).

    The reason NEVER repeats the field label: the caller puts it in front once, so the
    message reads "auto trigger (%) in compaction.yaml must be <= 100", not the label
    twice.

    The old check asked only `isinstance(value, int)` and reported a generic
    sentence, so ONE float surfaced as two identical errors and nothing said which
    value, why, or where to fix it. This returns a specific, human reason instead.

    An integral float (``70.0``) IS a valid integer setting: YAML/JSON numbers reach
    the harness as floats (``compaction.yaml`` ships ``trigger_pct: 70``, the overlay
    writes ``70.0``), so refusing it was a FALSE POSITIVE — the exact live bug.
    """
    from longrun.core import settings

    kind = field.get("type")
    if kind == "bool":
        if not isinstance(value, bool):
            return "must be true or false"
    elif kind == "int":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return "must be a whole number"
        if isinstance(value, float) and not float(value).is_integer():
            return "must be a whole number, but it has a decimal part"
    elif kind == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return "must be a number"
    elif kind in ("text", "textarea", "select"):
        if not isinstance(value, str):
            return "must be text"
    elif kind == "strlist":
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            return "must be a list of strings"
    elif kind == "rows":
        if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
            return "must be a list of rows"
    try:
        settings.coerce(field, value)
    except ValueError as exc:
        # `coerce` names the field and the bound it broke ("auto trigger (%) must be
        # <= 100"); drop the leading label because the caller adds it once.
        text = str(exc)
        label = str(field.get("label") or field.get("path") or "")
        prefix = label + " "
        return text[len(prefix):] if label and text.startswith(prefix) else text
    except Exception:  # noqa: BLE001 — an exotic value must not break the report
        return "is not accepted here"
    return ""


def validate_setting_values(sections: list[dict]) -> list[dict]:
    """Validate effective structured form values without returning bad values.

    Every issue is ISOLATED (JAG-2.5): it names the file, the field path, the owning
    Settings panel and the concrete reason, so two invalid values can never read as
    one duplicated message.
    """
    from longrun.core import settings

    issues = []
    for section in sections or []:
        if not isinstance(section, dict):
            continue
        filename = _safe_label(section.get("file"))
        panel = str(section.get("panel") or "")
        panel_label = settings.PANEL_LABELS.get(panel, "Config files")
        values = section.get("values") if isinstance(section.get("values"), dict) else {}
        for field in section.get("fields") or []:
            if not isinstance(field, dict):
                continue
            path = str(field.get("path") or "")
            value = values.get(path)
            if value is None:
                continue
            reason = _setting_reason(field, value)
            if not reason:
                continue
            label = str(field.get("label") or path or "setting")
            issues.append(_issue(
                "config.value_invalid", "error", "Invalid saved setting",
                "%s in %s %s. Fix it in Settings → %s, or edit the file directly."
                % (label, filename, reason, panel_label),
                "%s · %s" % (filename, label), action="config",
                file=filename, field=path, panel=panel))
    return issues



def _self_argv() -> list[str]:
    """This process's argv, split on NUL — the same bytes a local `ps` shows.

    Read from `/proc/self/cmdline` (not `sys.argv`) so the check sees exactly what
    a `ps`/`/proc/<pid>/cmdline` reader sees. Empty where `/proc` is absent
    (non-Linux) — the check then never fires.
    """
    try:
        with open("/proc/self/cmdline", "rb") as f:
            return [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def token_on_cmdline(argv=None) -> bool:
    """True when the bearer is passed on the command line (`--token <v>` / `--token=<v>`).

    Such a value is visible to every local process via `ps` and
    `/proc/<pid>/cmdline`. The server does NOT need it there: `--token` already
    defaults to `$LONGRUN_TOKEN` (`httpapi`), so the value belongs only in the
    service EnvironmentFile.
    """
    args = _self_argv() if argv is None else list(argv)
    for i, a in enumerate(args):
        if a.startswith("--token=") and len(a) > len("--token="):
            return True
        if a == "--token" and i + 1 < len(args):
            return True
    return False


def auth_issues(token_configured: bool, host: str, argv=None) -> list[dict]:
    """Warn when this server has no token; severity reflects network exposure.

    cc7298611b4f: the sibling failure is also named — a token passed ON THE COMMAND LINE
    (`--token <value>`) is readable by any local `ps`. An absent token leaves the
    server open; an argv token leaves the credential exposed. Both are the same
    credential, so both are diagnosed here.
    """
    if token_configured:
        if token_on_cmdline(argv):
            return [_issue(
                "auth.token_on_cmdline", "warning",
                "Longrun bearer is on the command line",
                "The bearer is passed as `--token <value>`, so `ps` and "
                "/proc/<pid>/cmdline expose it to any local process. Drop the flag and "
                "set LONGRUN_TOKEN in the service EnvironmentFile — the server reads it "
                "from the environment.",
                "Longrun token", action="keys")]
        return []
    bind = str(host or "").strip().lower()
    local_only = bind == "localhost"
    try:
        local_only = local_only or ipaddress.ip_address(bind.split("%", 1)[0]).is_loopback
    except ValueError:
        pass
    severity = "warning" if local_only else "error"
    message = (
        "No Longrun token is set. This is suitable only for localhost; add one in Settings → Keys."
        if local_only else
        "No Longrun token is set while this server is network-reachable. Set LONGRUN_TOKEN in Settings → Keys."
    )
    return [_issue("auth.token_missing", severity, "Longrun token is not configured",
                   message, "Longrun token", action="keys")]


def _models(provider: dict) -> set[str]:
    """Normalize a provider's configured model roster.

    A LOCAL provider is also completed from its live server roster: the UI lists
    an installed model that providers.yaml does not name, so flagging that same
    selection as "not configured" would be a false positive. The live map is the
    one shared cache (`providers.local_contexts`), never a second fetch.
    """
    result = set()
    rows = provider.get("models") or []
    if isinstance(rows, list):
        for entry in rows:
            value = entry.get("id") if isinstance(entry, dict) else entry
            if value is not None and str(value).strip():
                result.add(str(value).strip())
    if provider.get("local"):
        try:
            from longrun.model import providers as _providers
            result.update(_providers.local_contexts(provider.get("id")) or {})
        except Exception:  # noqa: BLE001 — live metadata is optional
            pass
    return result


def _provider_for_ref(ref: str, providers: dict[str, dict]) -> tuple[dict | None, str]:
    """Resolve a configured or bare model reference without contacting a provider."""
    if ":" in ref:
        provider_id, model_id = ref.split(":", 1)
        provider = providers.get(provider_id)
        return (provider, model_id) if provider else (None, model_id)
    for provider in providers.values():
        if ref in _models(provider):
            return provider, ref
    return None, ref


def validate_provider_config(config: dict, env: Mapping[str, str],
                             routing: dict, selected_model: str | None,
                             session_id: str | None = None) -> list[dict]:
    """Find selected/default/routed model configuration problems without network calls."""
    issues = []
    cfg = config if isinstance(config, dict) else {}
    raw_providers = cfg.get("providers")
    if not isinstance(raw_providers, list):
        return [_issue(
            "config.providers_invalid", "error", "Provider config is invalid",
            "The provider list must be a list. Review the provider configuration in Settings → Config files.",
            "providers.yaml", action="config")]
    providers = {}
    for provider in raw_providers:
        if not isinstance(provider, dict) or not str(provider.get("id") or "").strip():
            issues.append(_issue(
                "provider.entry_invalid", "error", "Provider entry is invalid",
                "Each provider needs a valid ID and mapping in Settings → Models.",
                "providers.yaml", action="models"))
            continue
        provider_id = str(provider["id"]).strip()
        if provider_id in providers:
            issues.append(_issue(
                "provider.id_duplicate", "error", "Provider ID is duplicated",
                "Give each provider a unique ID in Settings → Models.",
                provider_id, action="models"))
            continue
        if "models" in provider and not isinstance(provider.get("models"), list):
            issues.append(_issue(
                "provider.models_invalid", "error", "Provider model list is invalid",
                "Enter model IDs as a list in Settings → Models.",
                provider_id, action="models"))
        providers[provider_id] = provider
    safe_session = _safe_session(session_id)

    def check_ref(ref: object, source: str, severity: str, scope: str,
                  session: str | None = None) -> None:
        model_ref = _safe_ref(ref)
        if not model_ref:
            if ref is not None and str(ref).strip():
                issues.append(_issue(
                    "model.reference_invalid", severity, "Model reference is invalid",
                    "Use a configured provider and model ID in Settings → Models.",
                    source, action="models", scope=scope, session=session))
            return
        provider, model_id = _provider_for_ref(model_ref, providers)
        if provider is None:
            prefix = model_ref.split(":", 1)[0] if ":" in model_ref else ""
            known_provider = prefix in providers
            issues.append(_issue(
                "model.id_not_configured" if known_provider else "model.provider_unknown",
                severity,
                "Model ID is not configured" if known_provider else "Provider is not configured",
                "Add this exact model ID to its provider in Settings → Models."
                if known_provider else
                "Select a configured provider and model in Settings → Models.",
                source, action="models", scope=scope, session=session,
                model=model_ref))
            return
        provider_id = _safe_label(provider.get("id"), "provider")
        if model_id not in _models(provider):
            issues.append(_issue(
                "model.id_not_configured", severity, "Model ID is not in the provider list",
                "Add this model ID to the provider in Settings → Models. Diagnostics do not contact the provider.",
                provider_id, action="models", scope=scope, session=session,
                model=model_ref))
        base_url = str(provider.get("base_url") or "").strip()
        if not base_url:
            issues.append(_issue(
                "provider.base_url_missing", severity, "Provider URL is missing",
                "Set the provider's base URL in Settings → Models.",
                provider_id, action="models", scope=scope, session=session,
                model=model_ref))
        else:
            try:
                parsed_url = urlsplit(base_url)
                valid_url = parsed_url.scheme in ("http", "https") and bool(parsed_url.hostname)
            except ValueError:
                valid_url = False
            if not valid_url:
                issues.append(_issue(
                    "provider.base_url_invalid", severity, "Provider URL is invalid",
                    "Use a reachable HTTP or HTTPS base URL in Settings → Models.",
                    provider_id, action="models", scope=scope, session=session,
                    model=model_ref))
        env_name = str(provider.get("api_key_env") or "").strip()
        if env_name and not _ENV_NAME.fullmatch(env_name):
            issues.append(_issue(
                "provider.key_name_invalid", severity, "Provider key name is invalid",
                "Use an uppercase environment-variable name in Settings → Models.",
                provider_id, action="models", scope=scope, session=session,
                model=model_ref))
        elif env_name and not provider.get("local") and not (env or {}).get(env_name):
            issues.append(_issue(
                "provider.key_missing", severity, "Provider key is missing",
                "Set %s in Settings → Keys." % env_name,
                provider_id, action="keys", scope=scope, session=session,
                model=model_ref))

    configured_default = cfg.get("default")
    if configured_default is not None and not isinstance(configured_default, str):
        issues.append(_issue(
            "provider.default_invalid", "error", "Default model reference is invalid",
            "Set the default to a provider:model reference in Settings → Models.",
            "providers.yaml", action="models"))
        configured_default = None
    active_ref = str(selected_model or configured_default or "").strip()
    active_scope = "session" if safe_session else "global"
    check_ref(active_ref, "Selected chat model", "error", active_scope, safe_session)
    if configured_default and configured_default != active_ref:
        check_ref(configured_default, "Default chat model", "warning", "global")

    route_config = routing if isinstance(routing, dict) else {}
    roles = route_config.get("roles")
    if roles is not None and not isinstance(roles, dict):
        issues.append(_issue(
            "config.routing_invalid", "error", "Model routing config is invalid",
            "The roles setting must be a mapping. Review it in Settings → Config files.",
            "routing.yaml", action="config"))
        roles = {}
    if isinstance(roles, dict):
        for role_name, spec in roles.items():
            if not isinstance(spec, dict):
                issues.append(_issue(
                    "config.routing_role_invalid", "warning", "Routing role is invalid",
                    "This routing entry must be a mapping. Review it in Settings → Config files.",
                    "routing.yaml", action="config"))
                continue
            role = _safe_label(role_name, "routing")
            refs = [spec.get("model")]
            fallbacks = spec.get("fallbacks")
            if fallbacks is not None and not isinstance(fallbacks, list):
                issues.append(_issue(
                    "config.routing_fallbacks_invalid", "warning", "Model fallbacks are invalid",
                    "Routing fallbacks must be a list of model references.",
                    "routing.yaml", action="config"))
            if isinstance(fallbacks, list):
                refs.extend(fallbacks)
            for ref in refs:
                if ref:
                    check_ref(ref, "Routing · " + role, "warning", "global")

    if not active_ref:
        ready = any(
            isinstance(provider, dict) and provider.get("models")
            and (provider.get("local")
                 or not provider.get("api_key_env")
                 or bool((env or {}).get(str(provider.get("api_key_env")))))
            for provider in raw_providers)
        if not ready:
            missing_keys = sorted({
                str(provider.get("api_key_env"))
                for provider in raw_providers
                if isinstance(provider, dict) and not provider.get("local")
                and provider.get("models")
                and _ENV_NAME.fullmatch(str(provider.get("api_key_env") or ""))
                and not (env or {}).get(str(provider.get("api_key_env")))
            })
            key_hint = (" Missing keys: " + ", ".join(missing_keys[:5]) + "."
                        if missing_keys else "")
            issues.append(_issue(
                "model.none_available", "error", "No model is ready",
                "Add a provider key in Settings → Keys or configure a local model in Settings → Models."
                + key_hint,
                "Models", action="models"))
    # 2026-11-05: the retrieval re-ranker is a MODEL reference too. If it is on and
    # the ref does not resolve (a chat model, a typo, a missing provider), every
    # search silently falls back to rank fusion — say so instead of letting the
    # operator believe the second stage is running.
    try:
        from longrun.model import rerank
        rr = rerank.describe()
        if rr.get("enabled") and not rr.get("resolved"):
            issues.append(_issue(
                "config.rerank_unresolved", "warning",
                "The retrieval re-ranker is on but its model does not resolve",
                "Searches fall back to rank fusion. Pick a RERANK model in Settings → Models "
                "(an entry flagged `rerank: true` in providers.yaml).",
                "rerank.yaml", action="models"))
    except Exception:  # noqa: BLE001 — one broken check must not hide the rest
        pass
    return issues


def run_checks(checks: list[tuple[str, Callable[[], list[dict]]]],
               timings: dict | None = None) -> list[dict]:
    """Run all diagnostics independently; a broken check becomes one safe finding.

    `timings`, when given, is filled with the wall-clock milliseconds each check
    took (name -> ms). It is the measurement behind the cadence line: a healthy
    boot runs every check in single-digit seconds, so a check that takes minutes
    is the ONE fact the operator needs to see, and it is otherwise invisible.
    """
    issues = []
    for name, check in checks or []:
        source = _safe_label(name, "settings")
        _t0 = time.monotonic()
        try:
            result = check()
            if isinstance(result, list):
                issues.extend(issue for issue in result if isinstance(issue, dict))
            elif result:
                issues.append(_issue(
                    "diagnostics.check_failed", "warning", "Settings check returned invalid data",
                    "Longrun could not complete this check. Review this settings area.",
                    source, action="config"))
        except Exception:  # noqa: BLE001 — diagnostics must never break a session
            issues.append(_issue(
                "diagnostics.check_failed", "warning", "Settings check could not complete",
                "Longrun could not inspect this settings area. Review it in Settings.",
                source, action="config"))
        finally:
            if timings is not None:
                ms = round((time.monotonic() - _t0) * 1000.0, 1)
                timings[name] = ms
                # A check that takes minutes says WHY a cadence report lands late
                # (a boot warm served "still computing" for minutes with no line
                # naming the check). Two seconds is far above every healthy check.
                if ms >= 2000.0:
                    log.warning("diagnostics: check %r took %.1f ms", name, ms)
    return issues


def _unknown_tunable_issues() -> list[dict]:
    """Name a `tools.yaml` tunable key that is not a known key — a silent typo.

    The tunables sections (`context`/`shell`/`webhooks`/`telegram`/`limits`) match
    their DEFAULTS exactly, so a key outside that set is ignored by the accessors
    without a word (`context_limits.unknown_keys`, e3bbbe48db0b). arXiv:2603.20847 finds
    36.9% of real coding-tool bugs stem from configuration/API/integration errors;
    this makes the configuration half visible in the diagnostics.
    """
    try:
        from longrun.model import context_limits
        found = context_limits.unknown_keys().get("unknown") or []
    except Exception:  # noqa: BLE001 — diagnostics must never break a caller
        return []
    out = []
    for row in found:
        near = str(row.get("near") or "")
        out.append(_issue(
            "config.unknown_key", "warning", "Unknown setting key",
            "The `%s:` setting %r is not a known key, so it is ignored.%s"
            % (row.get("section"), row.get("key"),
               (" Did you mean %r?" % near) if near else ""),
            "%s: %s" % (row.get("section"), row.get("key")), action="config"))
    return out


def _config_sources() -> list[dict]:
    """List tracked YAML and known local overlays; absent optional files are skipped."""
    config_dir = os.path.join(REPO_ROOT, "config")
    data_dir = DATA_DIR
    candidates = []
    try:
        names = sorted(os.listdir(config_dir))
    except OSError:
        names = []
    for name in names:
        if name.endswith((".yaml", ".yml")):
            candidates.append({"name": name, "path": os.path.join(config_dir, name),
                               "format": "yaml",
                               "required": name in ("providers.yaml", "tools.yaml", "routing.yaml")})
    for name in ("providers.yaml", "tools.yaml", "routing.yaml"):
        if name not in names:
            candidates.append({"name": name, "path": os.path.join(config_dir, name),
                               "format": "yaml", "required": True})

    providers_local = os.environ.get("LONGRUN_PROVIDERS_LOCAL") or \
        os.path.join(config_dir, "providers.local.yaml")
    subagents_cfg = os.environ.get("LONGRUN_SUBAGENTS_CFG") or \
        os.path.join(config_dir, "subagents.yaml")
    explicit_hooks = os.environ.get("LONGRUN_HOOKS")
    hooks_overlay = os.environ.get("LONGRUN_HOOKS_OVERLAY") or (
        "" if explicit_hooks else os.path.join(data_dir, "hooks.overlay.yaml"))
    explicit_decisions = os.environ.get("LONGRUN_DECISIONS")
    decisions_overlay = os.environ.get("LONGRUN_DECISIONS_OVERLAY") or (
        "" if explicit_decisions else os.path.join(data_dir, "decisions.overlay.yaml"))
    mcp_json = os.path.join(config_dir, "mcp_clients.local.json")
    mcp_yaml = os.path.join(config_dir, "mcp_clients.local.yaml")
    candidates.extend([
        {"name": "providers.local.yaml", "path": providers_local, "format": "yaml"},
        {"name": "subagents.yaml", "path": subagents_cfg, "format": "yaml"},
        {"name": "mcp_clients.local.json", "path": mcp_json, "format": "json"},
        {"name": "mcp_clients.local.yaml", "path": mcp_yaml, "format": "yaml"},
        {"name": "compaction.local.yaml",
         "path": os.path.join(config_dir, "compaction.local.yaml"), "format": "yaml"},
        {"name": "tools.overlay.yaml",
         "path": os.path.join(data_dir, "tools.overlay.yaml"), "format": "yaml"},
        {"name": "tools.overlay.json",
         "path": os.path.join(data_dir, "tools.overlay.json"), "format": "json"},
        {"name": "hooks.overlay.yaml", "path": hooks_overlay, "format": "yaml"},
        {"name": "decisions.overlay.yaml", "path": decisions_overlay, "format": "yaml"},
        {"name": "index.overlay.yaml",
         "path": os.path.join(data_dir, "index.overlay.yaml"), "format": "yaml"},
        {"name": "config.json",
         "path": os.path.join(os.environ.get("LONGRUN_CONFIG_DIR")
                              or os.path.join(os.path.expanduser("~"), ".config", "longrun"),
                              "config.json"),
         "format": "json"},
    ])
    if explicit_hooks:
        candidates.append({"name": "hooks.active.yaml", "path": explicit_hooks,
                           "format": "yaml"})
    unique = []
    seen = set()
    for source in candidates:
        path = os.path.abspath(source["path"])
        key = os.path.normcase(path)
        if key not in seen:
            seen.add(key)
            unique.append({**source, "path": path})
    return unique


def _read_yaml(path: str) -> dict:
    """Read a YAML mapping without invoking loaders that may create defaults."""
    import yaml
    with open(path, "r", encoding="utf-8") as stream:
        value = yaml.safe_load(stream)
    return value if isinstance(value, dict) else {}


def _raw_routing() -> dict:
    """Read existing routing data without creating a missing config file."""
    path = os.path.join(REPO_ROOT, "config", "routing.yaml")
    if not os.path.isfile(path):
        return {}
    try:
        return _read_yaml(path)
    except Exception:  # noqa: BLE001 — parse issue is reported by config scan
        return {}


def _structured_setting_issues(config_issues: list[dict]) -> list[dict]:
    """Validate each schema-backed setting section independently."""
    from longrun.core import settings

    invalid_files = {
        issue.get("source") for issue in config_issues
        if issue.get("code") in ("config.invalid", "config.missing")
    }
    issues = []
    routing_path = os.path.join(REPO_ROOT, "config", "routing.yaml")
    routing_ready = os.path.isfile(routing_path) and "routing.yaml" not in invalid_files
    try:
        sections = (settings.sections() if routing_ready else
                    [section for section in settings.SECTIONS if section.get("id") != "routing"])
    except Exception:  # noqa: BLE001 — malformed routing must not hide other setting issues
        sections = [section for section in settings.SECTIONS if section.get("id") != "routing"]
        issues.append(_issue(
            "config.routing_invalid", "warning", "Routing settings could not be inspected",
            "Review model routing in Settings → Config files.",
            "routing.yaml", action="config"))
    for section in sections:
        filename = str(section.get("file") or "")
        if filename in invalid_files:
            continue
        path = os.path.join(REPO_ROOT, "config", filename)
        if not os.path.isfile(path):
            continue
        try:
            effective = settings.effective(filename)
            values = {
                field["path"]: settings.get_path(effective, field["path"])
                for field in (section.get("fields") or [])
                if field.get("path")
            }
            issues.extend(validate_setting_values([{
                "file": filename,
                "panel": section.get("panel") or "",
                "fields": section.get("fields") or [],
                "values": values,
            }]))
        except Exception:  # noqa: BLE001 — preserve other settings checks
            issues.append(_issue(
                "config.load_failed", "warning", "Settings could not be loaded",
                "Longrun could not inspect this settings section. Review it in Settings → Config files.",
                filename, action="config"))
    return issues


def backup_issues() -> list[dict]:
    """The 15-minute snapshot is the only insurance against a data-home wipe.

    2026-12-13: the data home was recreated empty and NO copy existed after
    2026-10-23 — six weeks of sessions lost. This check makes that failure
    LOUD in Diagnostics (and on the Data & Backup panel itself): unsafe
    location, no snapshot yet, a stale snapshot, an unreadable archive, or
    a dead timer each get one actionable issue. Read-only; never raises.
    """
    try:
        from longrun.util import paths
        issues = []
        bdir = paths.backup_dir()
        bfile = paths.backup_file()
        from longrun.util.fswrite import path_under as _inside
        if _inside(bdir, paths.DATA_DIR) or _inside(bdir, paths.HOME_DIR):
            issues.append(_issue(
                "backup.unsafe_location", "error",
                "The backup folder lives inside the data home",
                "A wipe of the data home would take the backup with it — the exact "
                "2026-12-13 failure. Move it outside in Settings ▸ Data & Backup.",
                "data:backup", panel="data"))
            return issues
        try:
            st = os.stat(bfile)
        except OSError:
            issues.append(_issue(
                "backup.none", "warning",
                "No snapshot yet",
                "The 15-minute snapshot has not landed at %s. If the timer is on, "
                "the first one arrives within 15 minutes; otherwise check "
                "longrun-data-backup.timer." % bdir,
                "data:backup", panel="data"))
            return issues
        if time.time() - st.st_mtime > 1800:
            issues.append(_issue(
                "backup.stale", "warning",
                "The snapshot is stale (%d min old)"
                % int((time.time() - st.st_mtime) / 60),
                "The last snapshot at %s is older than 30 minutes. The 15-minute "
                "timer probably stopped — check longrun-data-backup.timer." % bfile,
                "data:backup", panel="data"))
        entries = paths.backup_entries()
        if not {"data", "config"} <= set(entries):
            issues.append(_issue(
                "backup.incomplete", "error",
                "The snapshot does not hold the whole data folder",
                "%s does not contain both data/ and config/ — the snapshot is not "
                "correctly done. Re-run the backup (the timer does it every 15 "
                "minutes) and check Settings ▸ Data & Backup." % bfile,
                "data:backup", panel="data"))
        # The timer itself: local read, no network. Anything odd means skip.
        try:
            import subprocess
            r = subprocess.run(
                ["systemctl", "--user", "is-active", "longrun-data-backup.timer"],
                capture_output=True, text=True, timeout=3)
            if r.returncode != 0 and "inactive" in (r.stdout or ""):
                issues.append(_issue(
                    "backup.timer_dead", "warning",
                    "The 15-minute backup timer is not running",
                    "longrun-data-backup.timer is inactive, so no new snapshots "
                    "arrive. Start it with: systemctl --user start "
                    "longrun-data-backup.timer",
                    "data:backup", panel="data"))
        except Exception:  # noqa: BLE001 — systemctl absent/mocked: silent skip
            pass
        return issues
    except Exception:  # noqa: BLE001 — a backup read must never break diagnostics
        return []


def overlay_issues() -> list[dict]:
    """Operator-approved settings overlays are never silent about their loss.

    2026-12-13: approved checkboxes reverted to shipped defaults after a code
    change + restart — the overlay file had vanished with the recreated data
    home and nothing said so. `tools.overlay.yaml` is now backed up (`.bak` +
    a mirror in the bootstrap config dir) and healed on read; this check makes
    the three interesting states LOUD instead of a quiet revert: healed from
    backup (info), never backed up, or a `.local` file lost without a `.bak`.
    Read-only; never raises.
    """
    try:
        from longrun.tools import registry
        issues = []
        status = registry.overlay_status()
        if status == "restored":
            issues.append(_issue(
                "overlay.healed", "warning",
                "The tools overlay was healed from its backup",
                "tools.overlay.yaml was missing or corrupt and the `.bak`/mirror "
                "copy was restored, so approved values survived. Check why the "
                "live file disappeared (data-home wipe? manual delete?).",
                "data:tools.overlay.yaml", panel="data"))
        elif status == "corrupt":
            issues.append(_issue(
                "overlay.corrupt", "error",
                "The tools overlay is missing but a backup exists",
                "tools.overlay.yaml is absent while a `.bak`/mirror copy exists "
                "— the next load heals it. Save any approvals once to re-arm the "
                "live file.",
                "data:tools.overlay.yaml", panel="data"))
        elif status == "absent":
            # Fresh install OR a wiped home with no mirror yet. Only say
            # something when the service has sessions (a lived-in install).
            from longrun.util import paths
            if os.path.isdir(os.path.join(paths.DATA_DIR, "sessions")):
                issues.append(_issue(
                    "overlay.absent", "warning",
                    "No tools overlay on a lived-in data home",
                    "tools.overlay.yaml is absent, so every approval switch "
                    "reads the shipped default. If values were approved before, "
                    "restore the last snapshot (Settings ▸ Data & Backup) or "
                    "re-approve them.",
                    "data:tools.overlay.yaml", panel="data"))
        return issues
    except Exception:  # noqa: BLE001 — diagnostics must never break a caller
        return []


def governance_issues() -> list[dict]:
    """9e9f9719457e: surface an EXPLICIT exclusive-tool grant to a NON-top-leader.

    An explicit `allow_architect` grant reaches the EXCLUSIVE tools (`agent.*`,
    `team.*`, `provider.*`, `webui.*`, `kb.*`, `mcp.*`, `routine.*`, `job.*`). The
    NATURAL holder is a TOP org leader (granted by default) or a SYSTEM session; an
    explicit grant on anything else — a plain chat or an ordinary member, e.g. a
    verification agent — is the one case worth a second look, because a verifier must
    run the SAME public surfaces, unprivileged. Read-only; never raises.
    """
    try:
        from longrun.agent import architect as _lra
        holders = [r for r in _lra.privileged_sessions()
                   if r.get("source") == "explicit" and not r.get("top_leader")]
    except Exception:  # noqa: BLE001 — a governance read must never break diagnostics
        return []
    if not holders:
        return []
    names = ", ".join(
        "%s%s" % ((h.get("agent") or h["session"]),
                  (" \u201c%s\u201d" % h["name"]) if h.get("name") else "")
        for h in holders[:8])
    return [_issue(
        "governance.explicit_architect_grant", "warning",
        "%d session(s) hold an EXPLICIT exclusive-tool grant" % len(holders),
        "An explicit `allow_architect` grant reaches the exclusive "
        "(`agent.*`/`team.*`/`provider.*`/\u2026) tools: %s. A top leader holds this by "
        "default and needs no grant; a verification agent must stay unprivileged. Confirm "
        "with `forge.py architect access`, and revoke with `forge.py architect access "
        "<session> off`." % names,
        "architect:access", panel="tools")]


def guardrails_issues() -> list[dict]:
    """2cdd33caa115: a SHIPPED deny/always_ask brake ABSENT from the live policy is a fail-open.

    An overlay REPLACES a list (the operator's delta wins — `registry.py`), so an
    overlay that empties `always_ask`/`deny` silently drops a shipped safety rule.
    Measured live 2026-12-02: `git.run: always_ask: []` in the overlay disabled the
    `git push` / `--output` brakes (`classify('git.run', {'args': 'push'})` answered
    `auto`). Surface every shadowed shipped rule so a disabled brake cannot hide.
    Read-only; never raises.
    """
    try:
        from longrun.tools import registry
        shadowed = registry.policy_report().get("shadowed_rules") or []
    except Exception:  # noqa: BLE001 — a policy read must never break diagnostics
        return []
    if not shadowed:
        return []
    return [_issue(
        "guardrails.shadowed_rule", "warning",
        "%d shipped guardrail rule(s) are absent from the live policy" % len(shadowed),
        "A shipped deny/always_ask brake is not in the live policy: %s. An overlay that "
        "REPLACES a list can drop a safety rule — restore it (Settings ▸ Permissions, or "
        "drop the overlay override)." % ", ".join(str(r) for r in shadowed[:8]),
        "tools:policy", panel="tools")]


# f115ff90e6ff: the shells the operator's "restart after any mod" rule covers — the Python
# product and the served WebUI. A generated `__pycache__/*.pyc` (rewritten at every
# start) or a non-source file is NOT an edit.
_FRESHNESS_ROOTS = ("src/longrun", "webui")
_FRESHNESS_EXTS = (".py", ".html", ".js", ".css")
_FRESHNESS_SKIP_DIRS = {"__pycache__"}
_RESTART_GRACE = 2.0


def _dur_label(seconds: float) -> str:
    """A short human age ("12s"/"5m"/"2h"/"1d") — never a raw float."""
    s = int(max(0.0, seconds))
    if s < 90:
        return "%ds" % s
    if s < 5400:
        return "%dm" % (s // 60)
    if s < 172800:
        return "%dh" % (s // 3600)
    return "%dd" % (s // 86400)


def _newest_source(root: str) -> tuple[str, float] | None:
    """(relpath, mtime) of the newest real source under `src/longrun` + `webui`, or None.

    Only the file kinds a restart actually reloads count (`.py`/`.html`/`.js`/`.css`);
    `__pycache__` and dotted dirs are skipped so the bytecode the interpreter rewrites
    at every start never looks like an edit. Read-only; never raises.
    """
    newest: tuple[str, float] | None = None
    for sub in _FRESHNESS_ROOTS:
        for dirpath, dirnames, filenames in os.walk(os.path.join(root, sub)):
            dirnames[:] = [d for d in dirnames
                           if d not in _FRESHNESS_SKIP_DIRS and not d.startswith(".")]
            for name in filenames:
                if not name.lower().endswith(_FRESHNESS_EXTS):
                    continue
                path = os.path.join(dirpath, name)
                try:
                    mtime = os.stat(path).st_mtime
                except OSError:
                    continue
                if newest is None or mtime > newest[1]:
                    newest = (os.path.relpath(path, root), mtime)
    return newest


def service_freshness_issues(repo_root: str | None = None,
                             started: float | None = None,
                             data_dir: str | None = None) -> list[dict]:
    """f115ff90e6ff: name a RUNNING service whose build is OLDER than the product on disk.

    The operator's standing rule — *"restart the app after any codebase mod"* — is
    checkable only by comparing the process START (`core.health.BOARD.started`, the
    same epoch `/api/build` and `/api/health` count from) with the newest source mtime.
    A forgotten restart leaves the operator on an old build with NO visible signal
    (measured live 2026-12-02: `webui/assets/editor.js` was committed at 20:22 under a
    process that had started at 20:00, and the 20:34 merge again ran under a 20:33
    process). This turns that drift into a WARNING naming the file, so "my fix is not
    showing" has an answer instead of a guess. Read-only; never raises.
    """
    if started is None:
        try:
            from longrun.core import health as _health
            started = float(_health.BOARD.started)
        except Exception:  # noqa: BLE001 — a clock read must never break diagnostics
            return []
    try:
        started = float(started)
    except (TypeError, ValueError):
        return []
    if not started:
        return []
    # Post-merge gate (2026-12-27): a SELF merge records a pending restart+
    # diagnose obligation. Until a process started at/after the merge reads
    # diagnostics, it surfaces as service.stale — the code the ONE stale
    # watcher remediates — so a forgotten restart can never pass silently.
    # A diagnose read alone never clears it; only the restart does.
    try:
        from longrun.core import post_merge as _pm
        _pend = _pm.pending(data_dir)
        if _pend is not None:
            if float(started) >= float(_pend.get("at") or 0):
                _pm.clear_pending(data_dir)
            else:
                return [_issue(
                    "service.stale", "warning",
                    "Post-merge restart pending for %r" % (_pend.get("name") or "?"),
                    "Experiment %r merged at %s (commit %s) but this process "
                    "started before it, so the live build does not include it. "
                    "Restart the service and re-read diagnostics — the obligation "
                    "clears only after that restart." % (
                        _pend.get("name") or "?",
                        _pend.get("at") or "?",
                        _pend.get("merge_commit") or "?"),
                    "service:post-merge", panel="diagnostics")]
    except Exception:  # noqa: BLE001 — the gate must never break diagnostics
        pass
    newest = _newest_source(repo_root or REPO_ROOT)
    if not newest:
        return []
    rel, mtime = newest
    if mtime <= started + _RESTART_GRACE:
        return []
    return [_issue(
        "service.stale", "warning",
        "The running service is older than the code on disk",
        "A source file changed %s after this process started; the live build does not "
        "include it (newest: %s). Restart the service (`systemctl --user restart "
        "longrun`) and reload the page." % (_dur_label(mtime - started), rel),
        "service:freshness", file=rel, panel="diagnostics")]


def _worktree_idle_age_days() -> float:
    """The age (days) past which an UNMERGED worktree counts as IDLE (`runtime.*`).

    Config-bound, never hardcoded: `runtime.worktree_idle_age_days` (default 3). A
    missing/invalid value falls back to the default so the check never breaks.
    """
    raw = _diag_runtime().get("worktree_idle_age_days")
    if raw is None:
        return 3.0
    try:
        days = float(raw)
    except (TypeError, ValueError):
        return 3.0
    return days if days > 0 else 3.0


def _age_label(minutes: int) -> str:
    """A short human age from minutes (`90` -> `1.5 h`, `4320` -> `3 d`)."""
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        return "?"
    if minutes >= 2880:
        return "%d d" % round(minutes / 1440.0)
    if minutes >= 120:
        return "%.1f h" % (minutes / 60.0)
    return "%d min" % minutes


def worktree_issues(repo_root: str | None = None) -> list[dict]:
    """check: evolution worktrees/branches that break the git-housekeeping invariant.

    2026-12-26 (operator, "fixare longrun per sempre come codebase auto-evolutiva"):
    the standing rule is that an evo branch/worktree is CLOSED only when MERGED (or
    explicitly abandoned, with its state on the record) — unmerged branches left in
    silence are a diagnostics issue, not an oversight. Measured the same day: 18
    orphaned worktrees accumulated while nobody was watching, because NOTHING turned
    that silence into a signal.

    2026-12-31 (operator: the "close-on-merge" rule was only WRITTEN — five worktrees
    sat open on branches already merged because nothing OBSERVED it). This check now
    derives that observation. It emits THREE finding classes, all read-only and
    authoritative:

    * `evo.unmerged_branch` — a branch whose tip is NOT reachable from the checkout's
      OWN branch (`repogit.unmerged_branches`), still carrying unmerged LINES
      (`missing > 0`) and with NO `refs/notes/longrun` note. A branch already
      SUPERSEDED (`missing == 0`) or one carrying a note is silent.
    * `evo.merged_worktree_open` — a worktree (never the main checkout) whose branch is
      ALREADY MERGED into the checkout's own branch, is CLEAN and has NO live owner —
      a dangling merged WIP tree the harness closes itself (via
      `repogit.sweep_worktrees`).
    * `evo.worktree_idle_unmerged` — an UNMERGED worktree whose tip has been idle past
      `runtime.worktree_idle_age_days` (default 3) with no note: actionable, never
      auto-closed (merge it or abandon it explicitly).

    A clean repo yields none. Read-only; never raises.
    """
    root = repo_root or REPO_ROOT
    issues: list[dict] = []
    try:
        from longrun.core import repogit
        rep = repogit.unmerged_branches(root)
    except Exception:  # noqa: BLE001 — a git read must never break diagnostics
        rep = {}
    base = str(rep.get("base") or "") or "the checkout's branch"
    unmerged_names: set[str] = set()
    noted: set[str] = set()
    if rep.get("ok"):
        for row in (rep.get("detail") or []):
            name = str(row.get("name") or "")
            if not name:
                continue
            unmerged_names.add(name)
            if str(row.get("note") or "").strip():  # declared: the WHY travels with it
                noted.add(name)
                continue
            missing = row.get("missing")
            if missing == 0:                       # superseded: every line already in base
                continue
            _m = "?" if missing is None else str(missing)
            issues.append(_issue(
                "evo.unmerged_branch", "warning",
                "Branch %r is not merged and carries no note" % name,
                "The branch %r is not reachable from %s and still carries %s unmerged "
                "line(s) with no `refs/notes/longrun` note. Close it: merge it, or declare "
                "it abandoned with a note (`git note_add`) saying why it stays unmerged."
                % (name, base, _m),
                "git:branch:%s" % name, panel="diagnostics"))
    # (b) a worktree whose branch is ALREADY merged but still open (dangling WIP tree).
    try:
        from longrun.core import repogit as _rg
        merged = _rg.merged_open_worktrees(root)
    except Exception:  # noqa: BLE001 — never break diagnostics
        merged = []
    for row in merged:
        name = str(row.get("branch") or "")
        issues.append(_issue(
            "evo.merged_worktree_open", "warning",
            "Worktree for %r is merged but still open" % name,
            "The branch %r is already merged into %s and its worktree is clean with no "
            "live owner — a dangling merged WIP tree. The harness closes it "
            "automatically (`git worktree remove` + `git branch -d`, keeping the "
            "restore tags)." % (name, base),
            "git:worktree:%s" % name, panel="diagnostics"))
    # (c) an UNMERGED worktree idle past the config-bound age, with no note.
    idle_days = _worktree_idle_age_days()
    if unmerged_names:
        try:
            from longrun.core import repogit as _rg2
            wrep = _rg2.worktrees_report(root)
        except Exception:  # noqa: BLE001 — never break diagnostics
            wrep = {}
        tg = str(wrep.get("target") or "")
        idle_min = idle_days * 1440.0
        for row in (wrep.get("worktrees") or []):
            if row.get("main"):
                continue
            name = str(row.get("branch") or "").strip()
            if not name or name == tg or name not in unmerged_names or name in noted:
                continue
            age = row.get("age_min")
            if not isinstance(age, int) or age < idle_min:
                continue
            issues.append(_issue(
                "evo.worktree_idle_unmerged", "warning",
                "Worktree for %r is unmerged and idle %s" % (name, _age_label(age)),
                "The worktree of branch %r is not merged into %s and its tip has not "
                "moved in %s (over the %g-day idle threshold). Merge it, or abandon it "
                "explicitly: remove the worktree and declare why with a `refs/notes/longrun` "
                "note." % (name, base, _age_label(age), idle_days),
                "git:worktree:%s" % name, panel="diagnostics"))
    # (d) the INTEGRATION CHECKOUT ITSELF is dirty (autodebug 20270102-0620).
    #     Two plain `git merge` commits bypassed evolve.merge, so the derived-doc
    #     sync it normally commits was left as 3 modified tracked files and
    #     `self.info` read `1.3.4+g031c692f.dirty` — while diagnostics said
    #     total 0. Nothing OBSERVED a dirty trunk, so the state could sit there
    #     for ever and every later merge deadlocked on it.
    issues.extend(trunk_dirty_issues(root))
    return issues


def trunk_dirty_issues(repo_root: str | None = None) -> list[dict]:
    """`evo.trunk_dirty` — the integration checkout carries uncommitted changes.

    Read-only. Untracked files are NOT a dirty trunk (they are nobody's
    leftover to guess about); only modified/staged/deleted TRACKED paths count,
    which is exactly what makes `self.info` read `.dirty` and what blocks the
    next `evolve.merge` (its pre-gate refuses a dirty checkout).

    The remedy is named in the message and depends on the delta: a path whose
    content is byte-identical to the integration branch, or a generated doc
    whose only delta is the arch-stamp, is dropped by
    `evolve{action:'restore_trunk'}`; anything else is UNIQUE work to be
    committed inside a worktree first — never dropped by a diagnostic.
    """
    root = repo_root or REPO_ROOT
    if not _is_main_checkout(root):
        # a LINKED worktree is SUPPOSED to be dirty while work is in progress —
        # only the shared integration checkout is the contract this code guards
        # (evolve.review 2027-01-02, critical false positive).
        return []
    try:
        from longrun.core import repogit
        st = repogit.status(root)
    except Exception:  # noqa: BLE001 — a git read must never break diagnostics
        return []
    if not st.get("ok"):
        return []
    # CONFLICTED paths are a conflict, not a leftover: their remedy is to
    # resolve the merge, never `restore_trunk` (evolve.review 2027-01-02).
    if st.get("conflicted"):
        return []
    tracked = [r.get("path") for r in
               ((st.get("staged") or []) + (st.get("unstaged") or []))
               if isinstance(r, dict) and r.get("path")]
    if not tracked:
        return []
    names = sorted(set(tracked))
    return [_issue(
        "evo.trunk_dirty", "warning",
        "The integration checkout is DIRTY (%d file(s))" % len(names),
        "The shared checkout has %d uncommitted tracked change(s): %s%s. Until they are "
        "committed, `self.info` reads `.dirty` and the next `evolve.merge` refuses the "
        "checkout as DIRTY. If the delta is a derived leftover (byte-identical to the "
        "integration branch, or a generated doc whose only delta is the arch-stamp) "
        "drop it with `evolve{action:'restore_trunk'}`; otherwise commit it inside an "
        "evolve worktree first — never hand-edit the shared checkout."
        % (len(names), ", ".join(names[:6]),
           (" (+%d more)" % (len(names) - 6)) if len(names) > 6 else ""),
        # ONE stable identity for the class: a file-name id made a new
        # alphabetical first file a NEW issue, defeating dedup and cooldown.
        "git:trunk", panel="diagnostics")]


def _is_main_checkout(root: str) -> bool:
    """True when `root` is a git checkout's MAIN worktree, not a linked one.

    A linked worktree's `.git` is a FILE pointing at the main repo's
    `.git/worktrees/<name>`: `--git-dir` and `--git-common-dir` then DIFFER.
    Only the main checkout is the integration checkout the rule guards.
    """
    try:
        from longrun.core import repogit
        r = repogit._run(root, ["rev-parse", "--git-dir", "--git-common-dir"])
        if not r.get("ok"):
            return False
        parts = [ln.strip() for ln in (r.get("out") or "").splitlines() if ln.strip()]
        if len(parts) < 2:
            return False
        return (os.path.realpath(os.path.join(root, parts[0]))
                == os.path.realpath(os.path.join(root, parts[1])))
    except Exception:  # noqa: BLE001 — an unreadable checkout is never flagged
        return False


def mcp_issues() -> list[dict]:
    """check: an ENABLED MCP client that is configured but NOT working.

    <evidence>: the panel ``mcp`` is reserved by `_issue` (the whitelist) and its
    own Settings view diagnoses a broken client (`f378fa7aba8d`), but no
    `collect()` check ever filled it — so a broken MCP server (launcher missing,
    initialize failed, or connected with zero tools) produced NO badge finding.
    Reads the manager's IN-PROCESS state (`mcp_client.status`); never starts a
    client or sends a request. When MCP was never started, the subsystem is off
    and every client would read "not connected" — so stay silent. Read-only;
    never raises.
    """
    try:
        from longrun.interop import mcp_client
        st = mcp_client.status()
    except Exception:  # noqa: BLE001 — a status read must never break diagnostics
        return []
    if not st.get("started"):
        return []
    issues = []
    for name, c in sorted((st.get("clients") or {}).items()):
        if not isinstance(c, dict) or not c.get("enabled"):
            continue
        err = str(c.get("error") or "").strip()
        why = (": " + err) if err else ""
        if c.get("launcher_ok") is False:
            issues.append(_issue(
                "mcp.launcher_missing", "warning",
                "MCP server %r cannot launch" % name,
                "The MCP client %r needs the command %r, which is not on PATH here%s. "
                "Install the launcher (or fix its command), then reload MCP."
                % (name, c.get("launcher"), why),
                "mcp:%s" % name, panel="mcp"))
        elif not c.get("connected"):
            issues.append(_issue(
                "mcp.client_down", "warning",
                "MCP server %r is enabled but not connected" % name,
                "The MCP client %r is enabled but has no live session%s. Reconnect from "
                "Settings \u25b8 MCP (or restart the service)." % (name, why),
                "mcp:%s" % name, panel="mcp"))
        elif not int(c.get("tools") or 0):
            issues.append(_issue(
                "mcp.zero_tools", "warning",
                "MCP server %r is connected but exposes no tools" % name,
                "The MCP client %r is connected yet lists 0 tools%s \u2014 check its "
                "configuration (e.g. a filesystem server needs an allowed directory)."
                % (name, why),
                "mcp:%s" % name, panel="mcp"))
    return issues


#: The smallest missing-embedding SHARE worth a warning (a smaller tail is not
#: actionable — see `knowledge_issues`). `embedded == 0` warns regardless.
_EMBED_MISSING_SHARE = 0.01


def knowledge_issues() -> list[dict]:
    """check: the knowledge index whose EMBEDDINGS are incomplete (KB/embed).

    <evidence>: the panel ``knowledge`` is reserved and no check filled it. JAG-403
    measured a build that embedded 0 of N chunks and reported only a count; the
    index then silently falls back to keyword (bm25) retrieval, so a failing
    embedding endpoint left NO diagnostics signal. Reads the index status and the
    embedding module's last reason \u2014 both local. Lexical-only is a SUPPORTED mode:
    with no embedding model configured, missing vectors are expected, not a fault.
    Read-only; never raises.
    """
    try:
        from longrun.memory import knowledge
        st = knowledge.status()
    except Exception:  # noqa: BLE001 — an index read must never break diagnostics
        return []
    if not st.get("exists"):
        return []
    chunks = int(st.get("chunks") or 0)
    embedded = int(st.get("embedded") or 0)
    model = str(st.get("embed_model") or "").strip()
    if not model or chunks <= 0 or embedded >= chunks:
        return []
    # A couple of stale chunks beside a fully built index is NOT actionable: the
    # badge must not cry wolf on a 0.07% tail (measured here: 2 of 2856). Fire on a
    # TOTAL failure (nothing embedded) or a MEANINGFUL share missing \u2014 the JAG-403
    # "0 of 4810" case. `_EMBED_MISSING_SHARE` is the floor of a real gap.
    missing = chunks - embedded
    if embedded and (missing / chunks) < _EMBED_MISSING_SHARE:
        return []
    try:
        from longrun.model import embed
        reason = str(embed.last_error() or "")
    except Exception:  # noqa: BLE001
        reason = ""
    return [_issue(
        "knowledge.embeddings_missing", "warning",
        "%d of %d knowledge chunks have no embedding" % (chunks - embedded, chunks),
        "The knowledge index holds %d of %d chunks embedded, so semantic retrieval "
        "falls back to keyword search%s. Rebuild from Settings \u25b8 Knowledge (the "
        "embedding model %r is configured)."
        % (embedded, chunks, (": " + reason) if reason else "", model),
        "knowledge:index", panel="knowledge")]


def sandbox_issues() -> list[dict]:
    """check: an EXPLICIT sandbox backend this host cannot actually provide.

    <evidence>: JAG-431r4b \u2014 an explicit `sandbox.backend` that fails its probe used
    to silently fall back to HOST execution (an isolation regression invisible to
    the operator); the runtime now refuses, but only when the sandbox is USED.
    Nothing surfaces it beforehand, and the panel ``sandbox`` was reserved but
    unfilled. This reads the ALREADY CACHED probe (the health board probes once at
    startup) and NEVER forces one \u2014 no container is started here. Read-only; never
    raises.
    """
    try:
        from longrun.tools import sandbox
        cached = getattr(sandbox, "_probe_cache", None)
    except Exception:  # noqa: BLE001 — a probe read must never break diagnostics
        return []
    if not isinstance(cached, dict):
        return []
    requested = str(cached.get("requested") or "")
    if requested in ("", "none", "auto"):
        return []
    available = (cached.get("available") or {}).get(requested) or {}
    if available.get("ok"):
        return []
    return [_issue(
        "sandbox.backend_unavailable", "warning",
        "Sandbox backend %r is requested but not available" % requested,
        "The explicit sandbox backend %r failed its probe (%s); the runtime refuses to "
        "fall back to host execution. Install it, or set sandbox.backend=auto in "
        "Settings \u25b8 Sandbox." % (requested, available.get("detail") or "no detail"),
        "sandbox:probe", panel="sandbox")]


def summarize(issues: list[dict]) -> dict:
    """Count findings without treating optional information as actionable."""
    counts = {severity: 0 for severity in ("error", "warning", "info")}
    for issue in issues or []:
        severity = issue.get("severity")
        if severity in counts:
            counts[severity] += 1
    return {"errors": counts["error"], "warnings": counts["warning"],
            "info": counts["info"],
            "actionable": counts["error"] + counts["warning"]}


#: First-sighting stamp per issue CODE, so the badge can answer "since WHEN".
#: 2027-01-01 (operator, three screenshots): a bare COUNT that never says which
#: issue, since when and who is acting on it IS the bug. A code that disappears
#: is PRUNED, so the stamp measures the CURRENT streak, not the oldest sighting.
_SEEN_NAME = "diagnostics_seen.json"


def first_seen(issues, data_dir=None, now=None) -> dict:
    """{code: first-seen epoch} for the codes present in `issues`.

    Durable across restarts and bounded to the live codes. Best-effort: an
    unreadable store degrades to "first seen now", never to an exception.
    """
    base = str(data_dir) if data_dir else DATA_DIR
    path = os.path.join(base, _SEEN_NAME)
    prev: dict = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            prev = {str(k): float(v) for k, v in data.items()
                    if isinstance(v, (int, float))}
    except Exception:  # noqa: BLE001 — a missing stamp is a fresh stamp
        prev = {}
    now = float(now if now is not None else time.time())
    cur: dict = {}
    for issue in issues or []:
        if not isinstance(issue, dict):
            continue
        code = str(issue.get("code") or "")
        if not code:
            continue
        ts = issue.get("occurred_at")
        cur[code] = prev.get(code) or (float(ts) if isinstance(ts, (int, float)) else now)
    if cur != prev:
        try:
            from longrun.util import fswrite
            os.makedirs(base, exist_ok=True)
            fswrite.write_json(path, cur)
        except Exception:  # noqa: BLE001 — bookkeeping must never break diagnostics
            pass
    return cur


def _explain(issues, data_dir=None, now=None) -> list:
    """Attach an AGE and a REMEDIATION verdict to every issue (the badge's detail).

    The badge used to show a mute count. Each issue now carries `since`/`age_secs`
    (first sighting of the CURRENT streak) and `remediation` (auto_in_progress /
    exhausted / manual / disabled, with the attempt count and, for auto codes, the
    next attempt time) — so opening it always answers WHO is handling it.
    """
    now = float(now if now is not None else time.time())
    seen = first_seen(issues, data_dir=data_dir, now=now)
    try:
        from longrun.core import diagnostics_remediation as _rem
        issues = _rem.annotate(issues, data_dir=data_dir, now=now)
    except Exception:  # noqa: BLE001 — an explanation is an addition, never a failure
        pass
    out = []
    for issue in issues or []:
        if not isinstance(issue, dict):
            out.append(issue)
            continue
        first = seen.get(str(issue.get("code") or ""))
        if first is not None:
            issue = dict(issue,
                         since=time.strftime("%Y-%m-%dT%H:%M:%S",
                                             time.localtime(first)),
                         since_ts=first,
                         age_secs=max(0.0, now - first))
        out.append(issue)
    return out


def compaction_metrics(sessions_dir: str | None = None) -> dict:
    """Aggregate compaction quality from the durable stores (NOT an issue list).

    `collect()` above is a list of problems; compaction health is a MEASUREMENT,
    so it lives in its own `metrics.compaction` block and never becomes an
    issue. Three sources, all already written by a compaction:

    * the brief ledger `<sid>.compactions.jsonl` (memory/stores.py,
      `append_compaction_audit`): one row per compaction that had anchors —
      `anchors` / `retained` counts, the `missing` rows, and the `carry` text
      `compaction_brief.fit` appends when a critical anchor was lost;
    * the per-session record `session["compaction"]` (httpapi.compact_session):
      `tokens_before` / `tokens_after` for the last compaction of a session;
    * the session files themselves, for the denominator.

    RATIO BASIS — the trap this avoids: compact_session stats carry TWO pairs,
    a transcript-only pair (`input_tokens` -> `tokens_after`) and a prompt pair
    (`prompt_tokens_before` -> `prompt_tokens_after`: system prompt + per-turn
    context + transcript). The session record stores the PROMPT pair under
    `tokens_before`/`tokens_after`, so the ratio below divides after by before
    on that ONE basis. Mixing bases (transcript-after over prompt-before)
    would understate the shrink by exactly the system prompt (~13-18k tokens
    measured live 2026-12-15). `ratio_basis` names the basis in the payload.

    Carry-forward repair rate = of the events that LOST at least one anchor,
    the share whose ledger row carries a non-empty `carry` block (the repair
    `fit()` appends to the summary). Rates are None — never 0 or 1 — when
    their denominator is empty: at the time of writing the live store held
    39 sessions and ZERO compactions, and an empty store must read as
    "no compactions recorded", not as a fabricated score.
    """
    if sessions_dir is None:
        from longrun.util.paths import SESSIONS_DIR
        sessions_dir = SESSIONS_DIR
    out: dict[str, Any] = {
        "sessions_total": 0,
        "sessions_with_ledger": 0,
        "sessions_with_compaction_record": 0,
        "events": 0,
        "anchors_total": 0,
        "anchors_retained": 0,
        "anchors_lost": 0,
        "anchor_retention_rate": None,
        "events_with_missing_anchors": 0,
        "carry_forward_repairs": 0,
        "carry_forward_repair_rate": None,
        "tokens_before": 0,
        "tokens_after": 0,
        "prompt_ratio_after_before": None,
        "ratio_basis": ("prompt_tokens (system + turn context + transcript, "
                        "both sides)"),
        "last_compaction_ts": None,
        "corrupt_ledger_lines": 0,
        "note": None,
    }
    try:
        names = sorted(os.listdir(sessions_dir))
    except OSError:
        out["note"] = "no compactions recorded (session store unreadable)"
        return out
    for name in names:
        path = os.path.join(sessions_dir, name)
        if name.endswith(".compactions.jsonl"):
            rows = 0
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    lines = fh.readlines()
            except OSError:
                continue
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    out["corrupt_ledger_lines"] += 1
                    continue
                if not isinstance(row, dict):
                    out["corrupt_ledger_lines"] += 1
                    continue
                rows += 1
                out["events"] += 1
                anchors = int(row.get("anchors") or 0)
                retained = int(row.get("retained") or 0)
                out["anchors_total"] += anchors
                out["anchors_retained"] += retained
                missing = row.get("missing") or []
                if missing:
                    out["events_with_missing_anchors"] += 1
                    if str(row.get("carry") or "").strip():
                        out["carry_forward_repairs"] += 1
                ts = row.get("ts")
                if isinstance(ts, (int, float)):
                    cur = out["last_compaction_ts"]
                    out["last_compaction_ts"] = max(cur or 0, float(ts))
            if rows:
                out["sessions_with_ledger"] += 1
        elif name.endswith(".json") and not name.startswith("."):
            out["sessions_total"] += 1
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    doc = json.load(fh)
            except (OSError, ValueError):
                continue
            rec = doc.get("compaction") if isinstance(doc, dict) else None
            if isinstance(rec, dict) and rec.get("tokens_before"):
                out["sessions_with_compaction_record"] += 1
                out["tokens_before"] += int(rec.get("tokens_before") or 0)
                out["tokens_after"] += int(rec.get("tokens_after") or 0)
                ts = rec.get("ts")
                if isinstance(ts, (int, float)):
                    cur = out["last_compaction_ts"]
                    out["last_compaction_ts"] = max(cur or 0, float(ts))
    out["anchors_lost"] = out["anchors_total"] - out["anchors_retained"]
    if out["anchors_total"]:
        out["anchor_retention_rate"] = round(
            out["anchors_retained"] / out["anchors_total"], 4)
    if out["events_with_missing_anchors"]:
        out["carry_forward_repair_rate"] = round(
            out["carry_forward_repairs"] / out["events_with_missing_anchors"], 4)
    if out["tokens_before"]:
        out["prompt_ratio_after_before"] = round(
            out["tokens_after"] / out["tokens_before"], 4)
    if not out["events"] and not out["sessions_with_compaction_record"]:
        out["note"] = "no compactions recorded yet"
    return out


def _error_body_text(error: BaseException, limit: int = 4096) -> str:
    """Best-effort, bounded body text of a provider failure (never rendered).

    `urllib.error.HTTPError` carries the provider's JSON body in its file object;
    `str(error)` is only "HTTP Error 403: Forbidden". The body is read ONCE for
    the statuses whose meaning depends on it (401/402/403) and is never copied
    into an issue. A consumed or absent file object yields "".
    """
    body = getattr(error, "body", None)
    if isinstance(body, (bytes, bytearray)):
        return bytes(body)[:limit].decode("utf-8", "replace")
    if isinstance(body, str):
        return body[:limit]
    read = getattr(error, "read", None)
    if not callable(read):
        return ""
    try:
        raw = read(limit)
    except Exception:  # noqa: BLE001 — an absent/consumed fp is not a failure
        return ""
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)[:limit].decode("utf-8", "replace")
    return str(raw or "")[:limit]


def _body_excerpt(raw: str, limit: int = 200) -> str:
    """A REDACTED, TRUNCATED quote of the provider's own words, or "".

    2026-12-08: the fixed advice for a 403 ("this is not a key problem, check the
    account") is a GUESS, and the measured bodies contradict it: DeepSeek answered a
    payload error in the body, OpenRouter answered `key rejected`. `_error_body_text()`
    already read that body and threw it away, so the operator got a wrong hint and no
    clue. This turns the body into a short excerpt that can ride the issue.

    JSON bodies contribute `error.message` (their human sentence) only; anything else
    contributes the leading text. Whatever comes back passes the SAME allow-list
    redaction the file already uses for refs/labels, so a URL or a key in the body
    cannot reach the operator. An absent/empty body yields "" — the caller adds
    NOTHING, never an empty `(body: )` wrapper.
    """
    if not raw or not raw.strip():
        return ""
    text = ""
    try:
        doc = json.loads(raw)
    except (ValueError, TypeError):
        doc = None
    if isinstance(doc, dict):
        err = doc.get("error")
        if isinstance(err, dict):
            text = err.get("message") or err.get("detail") or ""
        elif isinstance(err, str):
            text = err
        if not text:
            text = doc.get("message") or doc.get("detail") or ""
    if not isinstance(text, str) or not text.strip():
        text = raw
    # Collapse whitespace, then drop anything that looks like a credential or a URL:
    # a body is provider-controlled text, so it is untrusted input.
    text = " ".join(str(text).split())
    text = re.sub(r"\bsk-[A-Za-z0-9._-]{6,}", "[key]", text)
    text = re.sub(r"\bBearer\s+[A-Za-z0-9._-]{6,}", "Bearer [key]", text)
    text = re.sub(r"\bhttps?://\S+", "[url]", text)
    text = re.sub(r"\b[A-Za-z0-9._-]*(?:api[_-]?key|token|secret)[A-Za-z0-9._-]*"
                  r"\s*[=:]\s*\S+", "[key]", text, flags=re.IGNORECASE)
    text = text.strip()
    if not text:
        return ""
    return text[:limit].rstrip()


def classify_model_error(error: BaseException, model: str | None = None,
                         session: str | None = None) -> dict:
    """Map a provider exception to a stable message without returning its body or URL."""
    status = getattr(error, "code", None)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    if status is None:
        match = re.search(r"\b(401|402|403|404|429|5\d{2})\b", str(error))
        status = int(match.group(1)) if match else None
    reason = getattr(error, "reason", None)
    text = str(error).lower()
    # 2026-12-08: the body's file object is CONSUMED by the first read, so it is
    # read exactly ONCE here and shared by the quota markers and the excerpt.
    # Reading it a second time for the excerpt answered "" (measured live).
    body_text = _error_body_text(error) if status in (400, 401, 402, 403, 422) else ""
    if status in (401, 402, 403):
        # The quota markers live in the provider BODY, not in `str(HTTPError)`.
        text += " " + body_text.lower()
    # Specific markers only: a bare "credit"/"billing"/"insufficient" also
    # appears in permission refusals ("insufficient permissions", "credit card
    # verification") that are NOT a quota. A 401 is ALWAYS the credential error;
    # only 402 and a 403 whose body names a limit are quota.
    quota = any(word in text for word in (
        "quota", "out of credits", "no credit", "credit balance",
        "credit limit", "key limit", "limit exceeded", "spending limit",
        "payment required", "insufficient credit", "insufficient quota",
        "insufficient funds"))
    if status == 402 or (status == 403 and quota):
        code = "provider.quota_exhausted"
    elif status == 403:
        code = "provider.request_forbidden"
    elif status == 401:
        code = "provider.auth_rejected"
    elif status == 404:
        code = "provider.model_not_found"
    elif status in (400, 422):
        code = "provider.request_rejected"
    elif status == 429:
        code = "provider.rate_limited"
    elif status is not None and status >= 500:
        code = "provider.unavailable"
    elif isinstance(error, (TimeoutError, socket.timeout)) or isinstance(
            reason, (TimeoutError, socket.timeout, ConnectionError)):
        code = "provider.unreachable"
    elif isinstance(error, OSError) or isinstance(reason, OSError):
        code = "provider.unreachable"
    else:
        code = "provider.request_failed"
    severity, title, message, action = _RUNTIME_MESSAGES[code]
    # 2026-12-08: a non-quota refusal carries provider-controlled text that
    # CONTRADICTS the fixed advice (measured: a payload error in a 403, `key rejected`
    # in another). The excerpt goes into the MESSAGE the operator reads — not into a
    # new issue field — because `781de7857709` pins that the raw body/URL never rides
    # the issue payload. A quota refusal adds nothing: its message is already exact.
    excerpt = (_body_excerpt(body_text)
               if body_text and code != "provider.quota_exhausted" else "")
    if excerpt:
        message = "%s Provider said: \u201c%s\u201d" % (message, excerpt)
    provider = str(model or "").split(":", 1)[0]
    return _issue(code, severity, title, message,
                  provider if provider else "Model provider",
                  action=action, scope="session" if session else "global",
                  session=session, model=model, occurred_at=time.time())


def _scrub(text, limit=800):
    """Truncate + remove the operator's secret VALUES and URL userinfo (2026-12-08)."""
    try:
        out = " ".join(str(text or "").split())
    except Exception:  # noqa: BLE001
        return ""
    try:
        from longrun.tools.tools import secret_values
        for value in secret_values():
            if value and value in out:
                out = out.replace(value, "[redacted-secret]")
    except Exception:  # noqa: BLE001 — a scrubber must survive a broken store
        pass
    out = re.sub(r"(?i)\b(https?|ftps?)://[^/\s@]+@", r"\1://[redacted]@", out)
    # A query string is where a URL-borne credential lives (`?token=…`): the
    # value is never part of a diagnosis.
    out = re.sub(r"(?i)([?&](?:token|api_key|apikey|key|secret|password)=)[^&\s]+",
                 r"\1[redacted]", out)
    return out[:limit]


# --- diagnostics auto-triggers (2026-12-15) ----------------------------------
# Problem (measured): `record_failure` published `turn.failure` and
# `report_model_failure` published `settings.diagnostic`, but nothing carried
# those events back into the MODEL's context: the turn after a
# `provider.request_failed` started blind and repeated the same mistake.
#
# The fix buffers ONE scrubbed note per (session, code) HERE — synchronously,
# inside the recording call, so there is no listener round-trip and the
# no-recursion guard is structural: a diagnostics bug cannot feed itself.
# `drain_auto_notes(session)` — called by the agent loop when it builds the
# next turn's context — returns and clears them. Keys are flat `context:`
# rows (`diagnostics_auto_*`, config-first via `model/context_limits.py`, the
# same chain as every budget).
_AUTO_LOCK = threading.Lock()
# (session, code) -> {"count", "first", "last", "text"} — guarded by _AUTO_LOCK.
_AUTO_PENDING: dict = {}


def _auto_cfg(key, default):
    """One flat `context:` key `diagnostics_auto_<key>` (config-first)."""
    try:
        from longrun.model.context_limits import get as _get
        got = _get("diagnostics_auto_" + key)
        return default if got is None else got
    except Exception:  # noqa: BLE001 — a broken config must not break the drain
        return default


def _auto_enabled():
    try:
        return bool(_auto_cfg("enabled", True))
    except Exception:  # noqa: BLE001
        return False


def _auto_queue(session, code, text, meta=None):
    """Buffer one note per (session, code): cooldown + repeat escalation.

    REPEAT: after `diagnostics_auto_repeat_threshold` hits of the same
    (session, code) the note says REPEATED — severity escalation without spam.
    `meta` carries the structured fields the note exposes to `pending_notes`
    (error_type/error for a turn failure, code/action for a classified issue).
    Never raises: a trigger is additive to the failure it reports.
    """
    if not session or not code:
        return
    try:
        now = time.time()
        cooldown = max(0, int(_auto_cfg("cooldown_secs", 300) or 0))
        repeat_threshold = max(1, int(_auto_cfg("repeat_threshold", 3) or 1))
        with _AUTO_LOCK:
            slot = _AUTO_PENDING.get((session, code))
            if slot is None:
                _AUTO_PENDING[(session, code)] = {
                    "count": 1, "first": now, "last": now,
                    "text": text, "meta": dict(meta or {})}
                return
            slot["count"] += 1
            slot["last"] = now
            slot.setdefault("meta", {})
            for k, v in (meta or {}).items():
                slot["meta"].setdefault(k, v)
            repeated = slot["count"] >= repeat_threshold
            if not repeated and now - slot["first"] < cooldown:
                return  # still cooling down: the note is already buffered
            slot["first"] = now
            slot["text"] = (("REPEATED x%d — " % slot["count"]) + text) \
                if repeated else text
    except Exception:  # noqa: BLE001 — a trigger must never break the failure path
        pass


def pending_notes(session=None):
    """Peek (do NOT clear) buffered auto-trigger notes as note DICTS.

    Each note carries `kind: diagnostics` plus the trigger's structured fields
    (error_type/error, or code/action) and its injected `text`. `session=None`
    returns EVERY session's notes (acceptance tests count globally); a session
    id returns only that session's, newest first.
    """
    try:
        with _AUTO_LOCK:
            keys = list(_AUTO_PENDING) if session is None else \
                [k for k in _AUTO_PENDING if k[0] == session]
            keys.sort(key=lambda k: _AUTO_PENDING[k]["last"], reverse=True)
            out = []
            for k in keys:
                slot = _AUTO_PENDING[k]
                note = dict(slot.get("meta") or {})
                note.setdefault("kind", "diagnostics")
                note["text"] = slot.get("text") or ""
                out.append(note)
            return out
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------------------
# Bounded serving — Diagnostics is the harness's FIRST surface (John,
# 2026-12-26): it must answer in ~1 s even under load, because every
# self-healing decision depends on it. Measured before this: a single
# collect() cost ~3 s in-process (2.4 s of it listing the backup tar) and
# >30 s over HTTP on a saturated server, so Settings → Diagnostics showed
# "Diagnostics unavailable" while the badge said "1 issue". The report is
# therefore served from a last-good cache: a fresh-enough report returns
# immediately; a recompute runs on ONE background thread; a caller waits at
# most `diagnostics_deadline_secs` and then gets the last-good report
# marked `stale` — never an unbounded wait, never a fabricated empty one.
# ---------------------------------------------------------------------------
_COLLECT_LOCK = threading.Lock()
_COLLECT_CACHE: dict = {"key": None, "ts": 0.0, "report": None}
#: The last-good report for the LAST key computed, whatever it was. The WebUI
#: asks with a key that carries its session + selected model
#: (`/api/diagnostics?session=&model=`, 17-settings-window.js), so an
#: exact-key-only cache is COLD on every UI call and the panel pays the whole
#: deadline. This slot lets any call answer AT ONCE from the latest report
#: (marked `stale`) while the exact-key recompute lands in the background
#: (2026-12-26: the declared bound is ~1 s, the exact-key-only cache measured
#: 3.0 s on the live path).
_COLLECT_GLOBAL: dict = {"ts": 0.0, "report": None}
_COLLECT_EVENT = threading.Event()
_COLLECT_RUNNING: dict = {"on": False}


def _diag_runtime() -> dict:
    # 2026-12-28: the owner of `config/tools.yaml` reads is `longrun.tools.registry`
    # (`section_config`), NOT `longrun.core.registry` — that module never existed,
    # so the import raised, `{}` came back and every `runtime:` key below
    # (`diagnostics_cache_secs`, `diagnostics_deadline_secs`) was silently ignored
    # while the hardcoded fallbacks ran. Proof: `_diag_runtime()` returned `{}`
    # against the shipped config.
    try:
        from longrun.tools import registry
        return registry.section_config("runtime", {}) or {}
    except Exception:  # noqa: BLE001
        return {}


def collect_bounded(session_id=None, model=None, host="127.0.0.1",
                    collect_fn=None) -> dict:
    """The /api/diagnostics serving path: cached, deadline-bounded.

    `collect_fn` is a test seam (defaults to this module's collect()).
    """
    fn = collect_fn or collect
    cfg = _diag_runtime()
    _ttl_v = cfg.get("diagnostics_cache_secs")
    ttl = float(_ttl_v) if isinstance(_ttl_v, (int, float)) else 5.0
    _dl_v = cfg.get("diagnostics_deadline_secs")
    # The module's own contract is "answer in ~1 s": the deadline is the ceiling
    # a caller may wait for the FIRST-ever report, and 3 s violated it.
    deadline = float(_dl_v) if isinstance(_dl_v, (int, float)) else 1.0
    key = (session_id, model, host)
    now = time.monotonic()
    with _COLLECT_LOCK:
        if (_COLLECT_CACHE["report"] is not None
                and _COLLECT_CACHE["key"] == key
                and now - _COLLECT_CACHE["ts"] <= ttl):
            return _COLLECT_CACHE["report"]
        have = (_COLLECT_CACHE["report"]
                if _COLLECT_CACHE["key"] == key else None)
        start = not _COLLECT_RUNNING["on"]
        if start:
            _COLLECT_RUNNING["on"] = True
            _COLLECT_EVENT.clear()

    def _work():
        try:
            report = fn(session_id=session_id, model=model, host=host)
            with _COLLECT_LOCK:
                _COLLECT_CACHE.update(
                    {"key": key, "ts": time.monotonic(), "report": report})
                _COLLECT_GLOBAL.update(
                    {"ts": time.monotonic(), "report": report})
        except Exception:  # noqa: BLE001 — cache keeps the last good report
            pass
        finally:
            with _COLLECT_LOCK:
                _COLLECT_RUNNING["on"] = False
            _COLLECT_EVENT.set()

    if start:
        threading.Thread(target=_work, daemon=True,
                          name="diagnostics-collect").start()
    # A LAST-GOOD report exists: serve it NOW, marked stale, while the recompute
    # lands in the background (2026-12-26, measured: the route waited the full
    # deadline on EVERY poll whose cache had merely expired, so the panel took
    # ~3 s to show data it already had). ONLY the first-ever report — no
    # last-good yet — waits, and then at most `deadline`, never unbounded.
    if have is not None:
        out = dict(have)
        out["stale"] = True
        out["stale_reason"] = "diagnostics recompute in progress"
        return out
    # No report for THIS key, but one exists for another (the WebUI's key carries
    # its session + model, so this is the normal case): answer AT ONCE from the
    # global last-good — the report is global bar the selected-model check — and
    # let the exact-key recompute land in the background. Never the deadline wait.
    with _COLLECT_LOCK:
        g_report = _COLLECT_GLOBAL["report"]
    if g_report is not None:
        out = dict(g_report)
        out["stale"] = True
        out["stale_reason"] = "diagnostics recompute in progress"
        return out
    _COLLECT_EVENT.wait(timeout=max(0.1, deadline))
    with _COLLECT_LOCK:
        report = _COLLECT_CACHE["report"] \
            if _COLLECT_CACHE["key"] == key else None
        running = _COLLECT_RUNNING["on"]
    if report is not None:
        if running:
            report = dict(report)
            report["stale"] = True
            report["stale_reason"] = "diagnostics recompute in progress"
        return report
    return {
        "ok": False,
        "generated_at": time.time(),
        # 2026-12-27: a still-computing placeholder is NOT an issue — the
        # badge counts summary.actionable verbatim, so reporting 1 here
        # showed a permanent fake "1 issue" while the first collect ran.
        "summary": {"errors": 0, "warnings": 0, "info": 0, "actionable": 0},
        "issues": [{
            "code": "diagnostics.unavailable",
            "severity": "warning",
            "scope": "global",
            "title": "Diagnostics is still computing",
            "message": "The first diagnostics report is still being computed; "
                       "it lands within seconds and this panel refreshes.",
            "source": "Diagnostics",
            "action": "config",
        }],
        "computing": True,
    }


def run_cadence(reason="periodic", host="127.0.0.1", session_id=None,
                model=None) -> dict:
    """Run diagnostics on a cadence TRIGGER and land it where the NEXT turn reads.

    Operator 2026-12-28: diagnostics could only be run by a WebUI poll or a live
    turn, so a WARNING found by an external trigger (after a landed change, on
    boot, periodically) had nowhere to go and the next turn started blind. This
    runs `collect()` ONCE and writes the fresh report into the ONE last-good
    cache `collect_bounded` serves — so the next turn's `queue_active_issue_notes`
    announces the warnings as a `[harness]` note. NO second store: the note queue
    is unchanged. Callers: the boot hook, the periodic scheduler and the
    post-merge path. Never raises (a trigger is best-effort).
    """
    if reason == "boot":
        print("[diagnostics] cadence start reason=boot", flush=True)
    _t0 = time.monotonic()
    try:
        report = collect(session_id=session_id, model=model, host=host)
    except Exception:  # noqa: BLE001 — a cadence run must never break its caller
        return {}
    _elapsed = time.monotonic() - _t0
    try:
        key = (session_id, model, host)
        now = time.monotonic()
        with _COLLECT_LOCK:
            _COLLECT_CACHE.update({"key": key, "ts": now, "report": report})
            _COLLECT_GLOBAL.update({"ts": now, "report": report})
    except Exception:  # noqa: BLE001
        pass
    try:
        from longrun.core.events import publish
        s = report.get("summary") or {}
        publish("diagnostics.cadence", reason=str(reason or ""),
                errors=int(s.get("errors") or 0),
                warnings=int(s.get("warnings") or 0))
    except Exception:  # noqa: BLE001 — a cadence event is additive
        pass
    if reason == "boot" or _elapsed >= 5.0:
        _ms = ((report.get("metrics") or {}).get("check_ms") or {})
        _slow = {k: v for k, v in _ms.items() if isinstance(v, (int, float)) and v >= 2000.0}
        print("[diagnostics] cadence done reason=%s elapsed=%.1fs%s"
              % (reason, _elapsed, (" slow_ms=%s" % _slow) if _slow else ""), flush=True)
    return report


def note_from_issue(issue):
    """Queue ONE scrubbed note for a classified issue dict; returns the sentence.

    The note lands in the ISSUE's session buffer (when the issue names one), so
    the next turn of that session sees code + action, not just the sentence.
    """
    try:
        if not isinstance(issue, dict):
            return None
        code = str(issue.get("code") or "diagnostic")
        message = str(issue.get("message") or issue.get("detail") or "")
        text = "Auto-diagnostics: %s — %s" % (code, _scrub(message, 300))
        session = issue.get("session")
        if session and _auto_enabled():
            meta = {"code": code}
            if issue.get("action"):
                meta["action"] = str(issue["action"])
            _auto_queue(_safe_session(session) or session, code, text, meta)
        return text
    except Exception:  # noqa: BLE001
        return None


#: One note per (session, ACTIVE-ISSUE signature): a set already announced is
#: not re-sent; a CHANGED set is. Guarded by _AUTO_LOCK.
_ISSUE_SIG: dict = {}
#: How many issue codes the single note names before it says "(+N more)".
_ISSUE_NOTE_CAP = 5


def queue_active_issue_notes(session):
    """Buffer ONE note naming the ACTIVE actionable issues for this session.

    Operator 2026-12-27: the diagnostics issues reach the agent only as a WebUI
    badge and a tool it must remember to call, so an agent that never calls
    `self.diagnostics` never learns its infrastructure is
    broken. This turns the SAME last-good report the badge reads into one
    `[harness]` note, queued once at the NEXT turn's context — never mid-run, so
    a live turn is never interrupted. Re-notifies only when the issue SET
    changes (`_ISSUE_SIG`), never per turn. `collect_bounded` is the one owner of
    the report and answers from the last-good cache, so this never blocks the
    turn. Never raises.
    """
    if not session or not _auto_enabled():
        return None
    try:
        report = collect_bounded(session_id=session)
        if isinstance(report, dict) and report.get("computing"):
            return None
        issues = report.get("issues") if isinstance(report, dict) else None
        actionable = [i for i in (issues or [])
                      if str(i.get("severity") or "") in ("error", "warning")
                      and str(i.get("code") or "") != "diagnostics.unavailable"]
        codes = sorted({str(i.get("code") or "diagnostic") for i in actionable})
        with _AUTO_LOCK:
            if not codes:
                _ISSUE_SIG.pop(session, None)
                return None
            sig = "\n".join(codes)
            if _ISSUE_SIG.get(session) == sig:
                return None  # unchanged set: already announced, do not nag
            _ISSUE_SIG[session] = sig
        extra = len(codes) - _ISSUE_NOTE_CAP
        text = ("Auto-diagnostics: %d active issue(s) — %s%s. Fix them with "
                'self.diagnostics.' %
                (len(codes), "; ".join(codes[:_ISSUE_NOTE_CAP]),
                 (" (+%d more)" % extra) if extra > 0 else ""))
        _auto_queue(session, "diagnostics.active_issues", text,
                    {"code": "diagnostics.active_issues",
                     "action": 'self.diagnostics'})
        return text
    except Exception:  # noqa: BLE001 — a note is additive, never load-bearing
        return None


def drain_auto_notes(session):
    """Return and CLEAR this session's buffered notes (list[str], maybe empty).

    Called by the agent loop when building the next turn's context. At most
    `diagnostics_auto_max_notes_per_turn` survive; the oldest overflow is
    dropped so the buffer never grows unbounded. Every failure inside is
    swallowed — the drain must never break the turn.
    """
    out = []
    if not session or not _auto_enabled():
        return out
    try:
        cap = max(1, int(_auto_cfg("max_notes_per_turn", 3) or 1))
        with _AUTO_LOCK:
            keys = [k for k in _AUTO_PENDING if k[0] == session]
            keys.sort(key=lambda k: _AUTO_PENDING[k]["last"], reverse=True)
            for k in keys[:cap]:
                out.append(_AUTO_PENDING[k]["text"])
                del _AUTO_PENDING[k]
            for k in keys[cap:]:
                del _AUTO_PENDING[k]
        try:
            from longrun.core.events import publish
            for text in out:
                publish("diagnostics.note", session=session, note=text)
        except Exception:  # noqa: BLE001 — the note is already in the turn
            pass
    except Exception:  # noqa: BLE001 — the drain must never break the turn
        return out
    return out


def reset_auto_notes():
    """Clear all buffered auto-trigger state (acceptance tests start clean)."""
    with _AUTO_LOCK:
        _AUTO_PENDING.clear()


def record_failure(error, session=None, where="turn", run=None):
    """Record the REAL exception behind a failed turn (2026-12-08).

    The operator-facing message must stay safe and stable (`classify_model_error` +
    its `75d513532094` pins), so the classification publishes a fixed sentence and
    the traceback was DISCARDED — measured 2026-12-08: the `architect` turn died on
    `provider.request_failed` ("review its provider settings") and NOTHING anywhere
    named the exception, which made the incident undiagnosable. This event carries
    the exception TYPE, a scrubbed one-line message and the traceback tail, so the
    next occurrence answers "what happened" from the event store alone.

    `where` names the site (`chat.model`, `chat.stream`, `chat.mcp`). Never raises:
    a failure record is additive to the failure itself.
    """
    try:
        import traceback as _tb
        from longrun.core.events import publish
        name = type(error).__name__ or "error"
        try:
            tb = _scrub(_tb.format_exc()[-6000:], 6000)
        except Exception:  # noqa: BLE001 — formatted only inside an except block
            tb = ""
        fields = {"what": str(where or "turn"), "error_type": name,
                  "error": _scrub(error), "traceback": tb}
        safe_session = _safe_session(session)
        if safe_session:
            fields["session"] = safe_session
        if run:
            fields["run"] = str(run)
        publish("turn.failure", **fields)
        if safe_session and _auto_enabled():
            _auto_queue(safe_session, name,
                        "Auto-diagnostics: last turn failed with %s: %s" %
                        (name, _scrub(fields["error"], 300)),
                        meta={"error_type": name, "error": _scrub(fields["error"], 300),
                              "where": str(where or "turn")})
        return {"type": name, "where": where, "session": safe_session}
    except Exception:  # noqa: BLE001 — recording must never break the failure path
        return None


def report_model_failure(error: BaseException, session: str | None,
                         model: str | None,
                         publisher: Callable[..., object]) -> dict:
    """Classify and publish a model failure without letting diagnostics break chat."""
    try:
        issue = classify_model_error(error, model=model, session=session)
    except Exception:  # noqa: BLE001 — preserve the original chat failure
        issue = _issue(
            "provider.request_failed", "error", "Model request failed",
            "The model request failed. Review its provider and model settings before retrying.",
            "Model provider", action="models", scope="session" if session else "global",
            session=session, model=model, occurred_at=time.time())
    safe_session = issue.get("session")
    try:
        publisher("chat.error", session=safe_session, error=issue["message"],
                  code=issue["code"], model=issue.get("model"))
    except Exception:  # noqa: BLE001 — persistence failure must not hide the user-facing error
        pass
    try:
        publisher("settings.diagnostic", **issue)
    except Exception:  # noqa: BLE001 — diagnostics are additive to the chat failure
        pass
    if safe_session and _auto_enabled():
        _auto_queue(safe_session, str(issue.get("code") or "diagnostic"),
                    note_from_issue(issue) or
                    ("Auto-diagnostics: %s" % issue.get("code")))
    return issue


def _dedupe(issues: list[dict]) -> list[dict]:
    """Keep one finding for each scope, code, source, model, and session."""
    out, seen = [], set()
    for issue in issues:
        key = (issue.get("scope"), issue.get("code"), issue.get("source"),
               issue.get("model"), issue.get("session"))
        if key not in seen:
            seen.add(key)
            out.append(issue)
    return sorted(out, key=lambda item: (
        _SEVERITY_ORDER.get(item.get("severity"), 3),
        item.get("source", ""), item.get("code", "")))


def _scheduler_metrics() -> dict:
    try:
        from longrun.core import scheduler as _sched
        return _sched.summary()
    except Exception:  # noqa: BLE001 - an optional subsystem reports empty
        return {"enabled": False, "jobs": 0, "runs_total": 0, "last_runs": []}


def _doc_review_metrics() -> dict:
    """The per-file doc-revision verdict, bounded, for the diagnostics card.

    Two readings of the same store per collect (this one and the issue
    provider) are deliberate: the card must state the SAME numbers the issues
    name, and a cached copy is exactly the staleness this feature exists to
    remove.
    """
    st = doc_review_state()
    if not st:
        return {"verdict": "unavailable", "files": []}
    return {"verdict": st.get("verdict"), "head": st.get("head"),
            "threshold": st.get("threshold"), "register": st.get("register"),
            "defects": st.get("defects"), "overdue": st.get("overdue"),
            "excluded": st.get("excluded"),
            "files": [{"path": f.get("path"), "verdict": f.get("verdict"),
                       "stamp_commit": f.get("stamp_commit"),
                       "commits_since": f.get("commits_since"),
                       "last_review": (f.get("last_review") or {}).get("date"),
                       "last_outcome": (f.get("last_review") or {}).get("outcome")}
                      for f in (st.get("files") or [])]}


def doc_review_state(repo_root: str | None = None) -> dict:
    """The doc-revision verdict, as a measurement (never raises, may be empty).

    The per-file drift the diagnostics CARD shows: how far the code moved past
    each document's last REAL review, and when that review happened. A clone
    with no register reports every file `never-reviewed`, which is the truth.
    """
    try:
        from longrun.core import docreview
        return docreview.status(repo_root or REPO_ROOT)
    except Exception:  # noqa: BLE001 — one unreadable store must not blank the surface
        return {}


def doc_review_issues(repo_root: str | None = None) -> list[dict]:
    """check: documents that claim a freshness nobody checked, and stale docs.

    2026-12-31 (operator): `arch_inventory` used to rewrite the date of every
    architecture document to today while its content was neither regenerated nor
    re-read, so a document could be silently obsolete and still look revised.
    The review register is the evidence, and this is where the lie surfaces:

    * `docs.stamp_unreviewed` (error) — a stamp with no review entry covering it.
      The ONE actionable defect: the date claims a revision that never happened.
    * `docs.review_overdue` (warning) — one issue naming the documents whose
      substance the code has outgrown past `doc_review.threshold_commits`, with
      the commits since each one's last real review and that review's date.
    * `docs.never_reviewed` (warning) — in the perimeter, never reviewed at all.

    Read-only; a clone with no register reports the truth instead of silence.
    """
    st = doc_review_state(repo_root)
    if not st:
        return []
    issues = []
    lies = [f for f in (st.get("files") or [])
            if f.get("verdict") == "unreviewed-stamp"]
    if lies:
        # ONE issue for the class, naming every file: `_issue` reduces `file` to a
        # basename and `_dedupe` keys on (scope, code, source), so a per-file issue
        # would let a second lying document with the same basename be dropped. The
        # per-file detail rides in the metric (`doc_review.files`), the sentence
        # here names the paths.
        shown = "; ".join("%s (stamp %s %s, newest entry covers %s)"
                          % (f.get("path"), f.get("stamp_commit"),
                             f.get("stamp_date") or "?", 
                             (f.get("last_review") or {}).get("to_commit") or "nothing")
                          for f in lies[:4])
        issues.append(_issue(
            "docs.stamp_unreviewed", "error",
            "%d document(s) claim a revision that was never made" % len(lies),
            "These carry an `arch-stamp` no review entry covers: %s. The date is a "
            "claim with no evidence behind it. Owned by the daily Doc Keeper round "
            "(routine `doc-keeper`, cron in config/docs.yaml `doc_review.cron`): it "
            "clears at the next scheduled round — do NOT delegate, send to, or "
            "otherwise trigger the Doc Keeper for it; agent-triggered rounds are "
            "refused by design." % shown,
            "docs:review", action="config", panel="diagnostics"))
    overdue = [f for f in (st.get("files") or []) if f.get("verdict") == "stale"]
    deferred = [f for f in (st.get("files") or []) if f.get("deferred")]
    if overdue or deferred:
        shown = "; ".join("%s (%s commits since the review of %s)"
                          % (f.get("path"), f.get("commits_since"),
                             ((f.get("last_review") or {}).get("date") or "?"))
                          for f in overdue[:4])
        if deferred:
            shown += ("%s%s: %s" % ("; " if shown else "", "deferred",
                                    ", ".join("%s (%s)" % (f.get("path"),
                                                           (f.get("deferred") or {}).get("note") or "no reason")
                                              for f in deferred[:4])))
        issues.append(_issue(
            "docs.review_overdue", "warning",
            "Documentation review is due (%d stale, %d deferred)"
            % (len(overdue), len(deferred)),
            "Stale past the threshold of %s commits, or knowingly deferred: %s. The "
            "Doc Keeper round (`doc-keeper`, config/docs.yaml `doc_review`) revises the "
            "perimeter against the code and records each outcome at its daily "
            "scheduled run — do NOT delegate, send to, or otherwise trigger the "
            "Doc Keeper for it; agent-triggered rounds are refused by design."
            % (st.get("threshold"), shown),
            "docs:review", action="config", panel="diagnostics"))
    never = [f.get("path") for f in (st.get("files") or [])
             if f.get("verdict") == "never-reviewed"]
    if never:
        issues.append(_issue(
            "docs.never_reviewed", "warning",
            "%d document(s) in the perimeter were never reviewed" % len(never),
            "No review entry covers: %s. Their freshness cannot be dated — a document "
            "without a reviewed point is exactly the limbo the review register exists to "
            "end (config/docs.yaml `doc_review.files` owns the perimeter, `excluded` "
            "states what is deliberately out)." % ", ".join(never[:6]),
            "docs:review", action="config", panel="diagnostics"))
    return issues


def resident_seed_issues() -> list[dict]:
    """check: every resident session (`architect.RESIDENTS`) has a role seed.

    2026-12-31 (autodebug 20261231-2311-architect-resident-session-doc-keeper-
    ships-with-no-role-seed): the Doc Keeper resident booted with an EMPTY
    ROLE.md because `role_seeds.RESIDENTS` lagged `architect.RESIDENTS` and
    the boot swallowed the failure. ONE error issue naming every unseeded
    resident — the same class-not-instance shape as `docs.stamp_unreviewed`.
    Read-only; an import failure reports the gap as an error, never silence.
    """
    try:
        # Lazy import, same idiom as governance_issues() above: core must not
        # import agent at module load (agent imports core), and
        # architect.RESIDENTS is the source of truth this check compares
        # against, so there is no cheaper low-level home for the id list.
        from longrun.agent import role_seeds
        missing = role_seeds.missing_seed_sessions()
        orphans = role_seeds.orphan_seed_sessions()
    except Exception as exc:  # noqa: BLE001 — a broken check must surface, not hide
        return [_issue(
            "residents.role_seed_missing", "error",
            "Resident role-seed check could not run",
            "The resident seed check failed (%s); a resident may be booting "
            "with an empty ROLE.md unseen." % _scrub(str(exc))[:200],
            "residents:seeds", action="config", panel="diagnostics")]
    if not missing and not orphans:
        return []
    issues = []
    if missing:
        issues.append(_issue(
        "residents.role_seed_missing", "error",
        "%d resident session(s) boot with no role seed" % len(missing),
        "These residents have no seed body in `role_seeds.RESIDENTS` and boot "
        "with an empty ROLE.md: %s. Add a seed body under "
        "`src/longrun/agent/role_seeds_data/` and register it in "
        "`role_seeds.RESIDENTS` (autodebug "
        "20261231-2311-architect-resident-session-doc-keeper-ships-with-no-role-seed)."
        % ", ".join(missing),
        "residents:seeds", action="config", panel="diagnostics"))
    if orphans:
        issues.append(_issue(
            "residents.role_seed_orphan", "error",
            "%d orphan role seed(s) name no resident" % len(orphans),
            "These seeds in `role_seeds.RESIDENTS` have no matching "
            "`architect.RESIDENTS` resident and can never seed anyone: %s. "
            "Remove the orphan entry or add the resident (autodebug "
            "20261231-2311-architect-resident-session-doc-keeper-ships-with-no-role-seed)."
            % ", ".join(orphans),
            "residents:seeds", action="config", panel="diagnostics"))
    return issues


def collect(session_id: str | None = None, model: str | None = None,
            host: str = "127.0.0.1") -> dict:
    """Collect local-only diagnostics; never sends a model or provider request.

    Past model failures are never replayed here: a fixed setup reads
    green, and only current configuration problems are listed.
    """
    safe_session = _safe_session(session_id)

    def _authentication() -> list[dict]:
        from longrun.core import server
        return auth_issues(bool(server.AUTH_TOKEN), host)

    def _configuration() -> list[dict]:
        config_issues = validate_config_sources(_config_sources())
        return (config_issues + _structured_setting_issues(config_issues)
                + _unknown_tunable_issues())

    def _models() -> list[dict]:
        from longrun.core import server
        from longrun.model import providers
        selected = model
        if not selected and safe_session:
            try:
                selected = (server.load_session(safe_session) or {}).get("model")
            except Exception:  # noqa: BLE001 — missing session data must not hide global checks
                selected = None
        providers.load_env()
        return validate_provider_config(
            providers.load(reload=True), dict(os.environ), _raw_routing(),
            selected, safe_session)

    def _channels() -> list[dict]:
        # Local state only: never a getMe call (diagnostics sends no network request).
        try:
            from longrun.core import telegram
            st = telegram.status()
        except Exception:  # noqa: BLE001 — a channel read must never break diagnostics
            return []
        issues = []
        if st.get("token_set") and not st.get("enabled"):
            issues.append(_issue(
                "telegram.not_onboarded", "warning",
                "Telegram token set but the channel is not onboarded",
                "A TELEGRAM_BOT_TOKEN is present, but the channel has no binding. "
                "Finish onboarding in Settings ▸ Channels, or clear the token.",
                "telegram:channel", panel="channels"))
        if st.get("enabled") and not st.get("running"):
            issues.append(_issue(
                "telegram.stopped", "warning",
                "Telegram channel is enabled but not running",
                "The channel is onboarded but its poller is stopped%s. Reconnect from "
                "Settings ▸ Channels (or restart the service)."
                % ((": " + str(st.get("last_error"))) if st.get("last_error") else ""),
                "telegram:channel", panel="channels"))
        return issues

    checks = [
        ("authentication", _authentication),
        ("configuration", _configuration),
        ("model providers", _models),
        ("channels", _channels),
        ("backup", backup_issues),
        ("overlays", overlay_issues),
        ("governance", governance_issues),
        ("guardrails", guardrails_issues),
        ("mcp", mcp_issues),
        ("knowledge", knowledge_issues),
        ("sandbox", sandbox_issues),
        ("service freshness", service_freshness_issues),
        ("worktrees", worktree_issues),
        # 2026-12-31: the documentation drift — the freshness verdict of the doc
        # perimeter (a stamp with no review behind it is the ONE error).
        ("doc review", doc_review_issues),
        # 2026-12-31: a resident with no role seed boots prompt-less — an error,
        # never a silent boot (autodebug 20261231-2311-…).
        ("resident seeds", resident_seed_issues),
    ]
    timings: dict = {}
    issues = _explain(_dedupe(run_checks(checks, timings)))
    return {
        "ok": True,
        "generated_at": time.time(),
        "summary": summarize(issues),
        "issues": issues,
        # A measurement, not a finding: compaction quality rides BESIDE the
        # issue list, never inside it (see compaction_metrics). `check_ms` is the
        # same kind of number: how long each settings check took, so a boot that
        # takes minutes says WHICH check held it.
        "metrics": {"compaction": compaction_metrics(),
                    "scheduler": _scheduler_metrics(),
                    "doc_review": _doc_review_metrics(),
                    "check_ms": timings},
    }

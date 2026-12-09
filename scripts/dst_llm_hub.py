#!/usr/bin/env python3
"""Multi-provider LLM connection hub for DST Mod Studio (stdlib only)."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen


ALLOWED_CAPABILITIES = ("chat", "stream", "vision", "image_gen")

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "deepseek": {"name": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "mode": "openai", "requires_key": True, "capabilities": ["chat", "stream"]},
    "siliconflow": {"name": "硅基流动 SiliconFlow", "base_url": "https://api.siliconflow.cn/v1", "model": "Qwen/Qwen2.5-7B-Instruct", "mode": "openai", "requires_key": True, "capabilities": ["chat", "stream", "vision", "image_gen"]},
    "moonshot": {"name": "Kimi / Moonshot", "base_url": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k", "mode": "openai", "requires_key": True, "capabilities": ["chat", "stream", "vision"]},
    "volcengine": {"name": "豆包火山方舟", "base_url": "https://ark.cn-beijing.volces.com/api/v3", "model": "doubao-1-5-pro-32k-250115", "mode": "openai", "requires_key": True, "capabilities": ["chat", "stream", "vision", "image_gen"]},
    "dashscope": {"name": "通义千问 DashScope", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus", "mode": "openai", "requires_key": True, "capabilities": ["chat", "stream", "vision", "image_gen"]},
    "openai": {"name": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini", "mode": "openai", "requires_key": True, "capabilities": ["chat", "stream", "vision", "image_gen"]},
    "ollama": {"name": "Ollama 本地模型", "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5-coder:7b", "mode": "ollama", "requires_key": False, "capabilities": ["chat", "stream", "vision"]},
    "custom": {"name": "自定义 OpenAI 兼容端点", "base_url": "", "model": "", "mode": "openai", "requires_key": True, "capabilities": ["chat", "stream"]},
}


def _normalize_capabilities(raw: Any, fallback: list[str] | None = None) -> list[str]:
    if isinstance(raw, list):
        cleaned: list[str] = []
        for item in raw:
            token = str(item or "").strip().lower()
            if token and re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", token) and token not in cleaned:
                cleaned.append(token)
        if cleaned:
            return cleaned
    return list(fallback or ["chat"])


@dataclass
class ProfileError(Exception):
    message: str

    def __str__(self) -> str:
        return self.message


def list_presets() -> list[dict[str, Any]]:
    return [{"id": key, **value.copy()} for key, value in PROVIDER_PRESETS.items()]


def mask_api_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return key[:4] + "..." + key[-4:]


def _is_masked_key(key: str) -> bool:
    return bool(key) and ("..." in key or bool(re.fullmatch(r"\*+", key)))


def _config_path(config_dir: str | os.PathLike[str] | None = None) -> Path:
    root = config_dir or os.environ.get("DST_MOD_STUDIO_CONFIG_DIR")
    return (Path(root) if root else Path.home() / ".config" / "dst-mod-studio") / "llm_profiles.json"


def _read_raw_profiles(config_dir: str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    path = _config_path(config_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        profiles = data.get("profiles", []) if isinstance(data, dict) else []
        return [p for p in profiles if isinstance(p, dict)]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError):
        return []


def _scrub(value: Any, key: str) -> Any:
    if not key:
        return value
    if isinstance(value, str):
        return value.replace(key, "[REDACTED]")
    if isinstance(value, list):
        return [_scrub(item, key) for item in value]
    if isinstance(value, dict):
        return {name: _scrub(item, key) for name, item in value.items()}
    return value


def _public_profile(profile: dict[str, Any]) -> dict[str, Any]:
    key = str(profile.get("api_key", ""))
    public = _scrub(dict(profile), key)
    public["api_key"] = mask_api_key(key)
    preset_caps = PROVIDER_PRESETS.get(str(public.get("provider", "custom")), {}).get("capabilities", ["chat"])
    public["capabilities"] = _normalize_capabilities(public.get("capabilities"), preset_caps)
    return public


def load_profiles(config_dir: str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    return [_public_profile(p) for p in _read_raw_profiles(config_dir)]


def _validate_base_url(value: Any) -> str:
    url = str(value or "").strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise ProfileError("Invalid base_url: control characters are not allowed")
    if not url:
        raise ProfileError("base_url is required")
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        raise ProfileError("Invalid base_url") from None
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ProfileError("base_url must be an http(s) URL without embedded credentials")
    return url.rstrip("/")


def _safe_profile(profile: dict[str, Any]) -> dict[str, Any]:
    provider = str(profile.get("provider", "custom"))
    preset = PROVIDER_PRESETS.get(provider)
    if preset is None:
        raise ProfileError("Unknown provider")
    merged = dict(preset)
    merged.update(profile)
    merged["provider"] = provider
    merged["api_key"] = str(merged.get("api_key", "") or "")
    merged["base_url"] = _validate_base_url(merged.get("base_url"))
    if merged["api_key"] and merged["api_key"] in merged["base_url"]:
        raise ProfileError("base_url must not contain the API key")
    merged["model"] = str(merged.get("model", "")).strip()
    if not merged["model"]:
        raise ProfileError("model is required")
    if merged.get("mode") not in ("openai", "ollama"):
        raise ProfileError("Unsupported API mode")
    merged["id"] = str(merged.get("id") or provider)
    merged["name"] = str(merged.get("name") or preset["name"])
    merged["capabilities"] = _normalize_capabilities(profile.get("capabilities"), preset.get("capabilities"))
    return merged


def _atomic_write(path: Path, text: str, failure_message: str) -> None:
    temp_name = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
        if os.name == "posix":
            try:
                os.chmod(temp_name, 0o600)
            except OSError:
                pass
        os.replace(temp_name, path)
    except OSError:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass
        raise ProfileError(failure_message) from None


def save_profile(profile: dict[str, Any], *, config_dir: str | os.PathLike[str] | None = None, keep_existing_key: bool = False) -> dict[str, Any]:
    """Create/update a profile. The returned key is always masked."""
    candidate = _safe_profile(dict(profile))
    current = _read_raw_profiles(config_dir)
    old = next((p for p in current if str(p.get("id")) == candidate["id"]), None)
    incoming = candidate.get("api_key", "")
    if old and (keep_existing_key or not incoming or _is_masked_key(incoming)):
        candidate["api_key"] = str(old.get("api_key", ""))
    elif _is_masked_key(incoming):
        candidate["api_key"] = ""
    rows = [p for p in current if str(p.get("id")) != candidate["id"]]
    rows.append(candidate)
    path = _config_path(config_dir)
    _atomic_write(path, json.dumps({"profiles": rows}, ensure_ascii=False, indent=2), "Unable to save profile")
    return _public_profile(candidate)


def delete_profile(profile_id: str, *, config_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    current = _read_raw_profiles(config_dir)
    removed_profile = next((p for p in current if str(p.get("id")) == str(profile_id)), None)
    rows = [p for p in current if str(p.get("id")) != str(profile_id)]
    removed = len(rows) != len(current)
    path = _config_path(config_dir)
    if removed:
        _atomic_write(path, json.dumps({"profiles": rows}, ensure_ascii=False, indent=2), "Unable to delete profile")
    result = {"ok": removed, "id": str(profile_id)}
    return _scrub(result, str((removed_profile or {}).get("api_key", "")))


def resolve_runtime_profile(profile_id: str | None = None, *, overrides: dict[str, Any] | None = None, config_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Resolve an internal profile, including its secret key for HTTP auth."""
    override = dict(overrides or {})
    if profile_id is not None:
        found = next((p for p in _read_raw_profiles(config_dir) if str(p.get("id")) == str(profile_id)), None)
        if found is None:
            raise ProfileError("Profile not found")
        base = found
    else:
        base = {}
    if override:
        base = {**base, **override}
    return _safe_profile(base or {"provider": "custom"})


def _endpoint(base_url: str, endpoint: str) -> str:
    base = _validate_base_url(base_url)
    if base.endswith(endpoint):
        return base
    return base + endpoint


def _request(url: str, payload: dict[str, Any] | None, profile: dict[str, Any], timeout: float) -> tuple[int, Any]:
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    key = str(profile.get("api_key", ""))
    if key:
        headers["Authorization"] = "Bearer " + key
    request = Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read(1_048_576).decode("utf-8", errors="replace")
            status = response.status
    except HTTPError as exc:
        try:
            exc.close()
        except Exception:
            pass
        return int(exc.code), None
    except Exception:
        return 0, None
    try:
        return status, json.loads(body) if body else {}
    except (ValueError, TypeError):
        return status, {}


def _latency(start: float) -> int:
    return round((time.monotonic() - start) * 1000)


def _public_result(result: dict[str, Any], profile: dict[str, Any] | None = None) -> dict[str, Any]:
    return _scrub(result, str((profile or {}).get("api_key", "")))


def ping_profile(profile_id: str | None = None, *, overrides: dict[str, Any] | None = None, timeout: float = 15.0, config_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    start = time.monotonic()
    provider = ""
    model = ""
    try:
        profile = resolve_runtime_profile(profile_id, overrides=overrides, config_dir=config_dir)
        provider, model = profile["provider"], profile["model"]
        if profile["mode"] == "ollama":
            status, data = _request(_endpoint(profile["base_url"], "/models"), None, profile, timeout)
            if 200 <= status < 300:
                return _public_result({"ok": True, "latency_ms": _latency(start), "provider": provider, "model": model, "message": "连接成功", "error": ""}, profile)
            root = urlsplit(profile["base_url"])
            native = urlunsplit((root.scheme, root.netloc, "/api/tags", "", ""))
            status, data = _request(native, None, profile, timeout)
        else:
            status, data = _request(_endpoint(profile["base_url"], "/models"), None, profile, timeout)
            if not 200 <= status < 300:
                status, data = _request(_endpoint(profile["base_url"], "/chat/completions"), {"model": model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 8}, profile, timeout)
        ok = 200 <= status < 300
        error = "" if ok else (f"HTTP {status}" if status else "连接失败")
        return _public_result({"ok": ok, "latency_ms": _latency(start), "provider": provider, "model": model, "message": "连接成功" if ok else "连接失败", "error": error}, profile)
    except ProfileError as exc:
        return {"ok": False, "latency_ms": _latency(start), "provider": provider, "model": model, "message": "连接失败", "error": str(exc)}
    except Exception:
        return _public_result({"ok": False, "latency_ms": _latency(start), "provider": provider, "model": model, "message": "连接失败", "error": "连接失败"}, locals().get("profile"))


def chat_completion(messages: list[dict[str, Any]], *, profile_id: str | None = None, overrides: dict[str, Any] | None = None, temperature: float = 0.2, max_tokens: int = 2048, timeout: float = 60.0, config_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    start = time.monotonic()
    provider = model = ""
    try:
        profile = resolve_runtime_profile(profile_id, overrides=overrides, config_dir=config_dir)
        provider, model = profile["provider"], profile["model"]
        payload = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        url = _endpoint(profile["base_url"], "/chat/completions")
        status, data = _request(url, payload, profile, timeout)
        if profile["mode"] == "ollama" and status == 404:
            parsed = urlsplit(profile["base_url"])
            native = urlunsplit((parsed.scheme, parsed.netloc, "/api/chat", "", ""))
            native_payload = {"model": model, "messages": messages, "stream": False, "options": {"temperature": temperature, "num_predict": max_tokens}}
            status, data = _request(native, native_payload, profile, timeout)
            content = ((data or {}).get("message") or {}).get("content", "") if isinstance(data, dict) else ""
            usage = {k: data[k] for k in ("prompt_eval_count", "eval_count") if isinstance(data, dict) and k in data}
        else:
            choices = (data or {}).get("choices", []) if isinstance(data, dict) else []
            content = ""
            if choices:
                content = ((choices[0].get("message") or {}).get("content", ""))
            usage = (data or {}).get("usage", {}) if isinstance(data, dict) else {}
        ok = 200 <= status < 300
        return _public_result({"ok": ok, "content": content if ok else "", "model": model, "provider": provider, "usage": usage if ok else {}, "latency_ms": _latency(start), "error": "" if ok else (f"HTTP {status}" if status else "连接失败")}, profile)
    except ProfileError as exc:
        return {"ok": False, "content": "", "model": model, "provider": provider, "usage": {}, "latency_ms": _latency(start), "error": str(exc)}
    except Exception:
        return _public_result({"ok": False, "content": "", "model": model, "provider": provider, "usage": {}, "latency_ms": _latency(start), "error": "连接失败"}, locals().get("profile"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DST Mod Studio LLM API hub")
    parser.add_argument("command", choices=("presets", "list", "save", "delete", "ping", "chat"))
    parser.add_argument("value", nargs="?", help="profile ID or JSON profile/messages")
    parser.add_argument("extra", nargs="?", help="JSON chat messages when value is a profile ID")
    parser.add_argument("--config-dir")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    try:
        if args.command == "presets":
            result = list_presets()
        elif args.command == "list":
            result = load_profiles(args.config_dir)
        elif args.command == "save":
            if not args.value:
                raise ProfileError("save requires a JSON profile")
            result = save_profile(json.loads(args.value), config_dir=args.config_dir)
        elif args.command == "delete":
            if not args.value:
                raise ProfileError("delete requires a profile ID")
            result = delete_profile(args.value, config_dir=args.config_dir)
        elif args.command == "ping":
            result = ping_profile(args.value, config_dir=args.config_dir)
        else:
            if not args.value:
                raise ProfileError("chat requires a profile ID and JSON messages")
            if args.extra:
                messages = json.loads(args.extra)
                result = chat_completion(messages, profile_id=args.value, config_dir=args.config_dir)
            else:
                request_data = json.loads(args.value)
                if not isinstance(request_data, dict) or "messages" not in request_data:
                    raise ProfileError("chat JSON must include messages and profile_id")
                result = chat_completion(request_data["messages"], profile_id=request_data.get("profile_id"), config_dir=args.config_dir)
        print(json.dumps(result, ensure_ascii=False) if args.as_json else json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if not isinstance(result, dict) or result.get("ok", True) else 1
    except (ProfileError, ValueError, TypeError):
        result = {"ok": False, "error": "Invalid command input"}
        print(json.dumps(result, ensure_ascii=False) if args.as_json else "Invalid command input", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

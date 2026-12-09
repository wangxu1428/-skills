#!/usr/bin/env python3
"""Constrained TODO slot editing and lint-guided DST Lua repair."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))


@dataclass(frozen=True, slots=True)
class SlotRegion:
    slot_id: str
    rel_path: str
    start_offset: int
    end_offset: int
    start_line: int
    end_line: int
    description: str
    original_code: str
    scope: str = "slot"
    slot_name: str = "slot_1"
    legacy_slot_id: str = ""


@dataclass(frozen=True, slots=True)
class VerifyResult:
    """Unified pluggable verifier result contract (v3.0 static/asset -> v3.5 runtime server)."""

    passed: bool
    stage: str
    slot_id: str | None = None
    line_no: int | None = None
    error_msg: str = ""
    graph_api_signatures: list[str] = field(default_factory=list)
    doctor_prescription: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _infer_slot_scope(rel_path: str, description: str) -> str:
    norm = rel_path.replace("\\", "/").lower()
    desc_l = description.lower()
    if "recipe" in desc_l:
        return "recipe"
    if "postinit" in desc_l:
        return "postinit"
    if "configuration" in desc_l:
        return "config_options"
    if norm.endswith("modinfo.lua"):
        return "modinfo"
    if norm.endswith("strings.lua") or norm.endswith("_strings.lua"):
        return "strings"
    if "prefabs/" in norm:
        return "master_postinit"
    if "explicitly delimited" in desc_l:
        return "explicit"
    return "modmain"


def build_slot_line_map(slots: list[SlotRegion]) -> list[dict[str, Any]]:
    """Build machine-readable slot_id <-> line-range mapping for stack-trace reverse lookup."""
    return [
        {
            "slot_id": s.slot_id,
            "legacy_slot_id": s.legacy_slot_id,
            "rel_path": s.rel_path,
            "scope": s.scope,
            "slot_name": s.slot_name,
            "start_line": s.start_line,
            "end_line": s.end_line,
            "start_offset": s.start_offset,
            "end_offset": s.end_offset,
            "description": s.description,
        }
        for s in slots
    ]


def lookup_slot_by_line(slot_line_map: list[dict[str, Any]], rel_path: str | None, line_no: int | None) -> str | None:
    """Reverse-lookup canonical slot_id from a file path and 1-based line number."""
    if not rel_path or line_no is None:
        return None
    norm_target = str(rel_path).replace("\\", "/").lstrip("./").lower()
    for entry in slot_line_map:
        entry_rel = str(entry.get("rel_path", "")).replace("\\", "/").lstrip("./").lower()
        if entry_rel == norm_target or norm_target.endswith("/" + entry_rel):
            if int(entry["start_line"]) <= int(line_no) <= int(entry["end_line"]):
                return str(entry["slot_id"])
    return None


def _module(name: str, filename: str):
    path = SCRIPT_DIR / filename
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _byte_offset(text: str, char_offset: int) -> int:
    return len(text[:char_offset].encode("utf-8"))


def _slot_end(text: str, marker_end: int, rel: str, marker_index: int) -> tuple[int, str]:
    """Return character end and safe boundary for generated unpaired markers."""
    tail = text[marker_end:]
    normalized = rel.replace("\\", "/").lower()
    recipe = re.search(r"\bAddRecipe2\s*\(", tail)
    if recipe:
        brace = tail.find("{", recipe.end())
        if brace >= 0:
            depth = 0
            for pos in range(brace, len(tail)):
                if tail[pos] == "{":
                    depth += 1
                elif tail[pos] == "}":
                    depth -= 1
                    if depth == 0:
                        return marker_end + pos, "recipe ingredient list"
            return marker_end, "unbounded recipe slot rejected"
    if normalized.endswith("strings.lua") or normalized.endswith("_strings.lua"):
        return len(text), "localized leaf strings"
    if normalized.endswith("modinfo.lua"):
        if re.match(r"\s*configuration_options\s*=", tail):
            end = re.search(r"(?m)^\s*}\s*$", tail)
            return (marker_end + end.start() if end else marker_end), "configuration option entries"
        end = re.search(r"(?m)^\s*(?:forumthread|api_version|dst_compatible)\s*=", tail)
        return (marker_end + end.start() if end else marker_end), "mod metadata assignments"
    if "prefabs/" in normalized:
        stops = [
            (r"(?m)^\s*inst:AddComponent\(\"finiteuses\"\)", "weapon component boundary"),
            (r"(?m)^\s*inst:AddComponent\(\"equippable\"\)", "equippable component boundary"),
            (r"(?m)^\s*inst:AddComponent\(\"perishable\"\)", "perishable component boundary"),
            (r"(?m)^\s*MakeSmallBurnable\(", "building lifecycle boundary"),
            (r"(?m)^\s*inst:AddComponent\(\"inspectable\"\)", "potion fixed components"),
            (r"(?m)^\s*inst:SetStateGraph\(", "follower stategraph boundary"),
            (r"(?m)^\s*inst\.OnSave\s*=", "character save hooks boundary"),
            (r"(?m)^\s*return inst\s*$", "prefab constructor return"),
        ]
        candidates = [(m.start(), label) for pattern, label in stops if (m := re.search(pattern, tail)) and m.start() > 0]
        if candidates:
            rel_end, label = min(candidates)
            return marker_end + rel_end, label
        return marker_end, "unbounded prefab slot rejected"
    if normalized.endswith("modmain.lua"):
        cb = re.search(r"(?m)^\s*AddPrefabPostInit\(", tail)
        if cb:
            guard = re.search(r"(?m)^\s*end\s*$", tail[cb.end():])
            if guard:
                body_start = marker_end + cb.end() + guard.end()
                close = re.search(r"(?m)^\s*end\)\s*$", text[body_start:])
                return (body_start + close.start() if close else body_start), "PostInit callback body"
    return marker_end, "unbounded slot rejected"


def extract_slots(mod_dir: Path) -> list[SlotRegion]:
    """Find TODO edit regions, bounded by paired markers or known scaffold structure."""
    root = Path(mod_dir).resolve()
    found: list[SlotRegion] = []
    for path in sorted(root.rglob("*.lua")):
        rel_parts = path.relative_to(root).parts
        if path.is_symlink() or any(part.startswith(".") for part in rel_parts) or path.name.endswith(".bak"):
            continue
        resolved = path.resolve()
        if root not in resolved.parents:
            continue
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        norm_rel = path.relative_to(root).as_posix()
        markers = list(re.finditer(r"(?m)^[ \t]*--\s*TODO_EDIT_HERE\b[^\r\n]*(?:\r?\n|$)", text))
        for idx, marker in enumerate(markers, 1):
            content_start = marker.end()
            slot_start = content_start
            paired = re.search(r"(?m)^[ \t]*--\s*END_TODO_EDIT_HERE\b[^\r\n]*", text[content_start:])
            next_marker = re.search(r"(?m)^[ \t]*--\s*TODO_EDIT_HERE\b", text[content_start:])
            if paired and (next_marker is None or paired.start() < next_marker.start()):
                char_end = content_start + paired.start()
                desc = "explicitly delimited TODO slot"
            else:
                char_end, desc = _slot_end(text, content_start, norm_rel, idx)
                tail = text[content_start:]
                recipe = re.search(r"\bAddRecipe2\s*\(", tail)
                if recipe:
                    brace = tail.find("{", recipe.end())
                    if brace >= 0:
                        slot_start = content_start + brace + 1
                elif desc == "PostInit callback body":
                    cb = re.search(r"(?m)^\s*AddPrefabPostInit\(", tail)
                    guard = re.search(r"(?m)^\s*end\s*$", tail[cb.end():]) if cb else None
                    if cb and guard:
                        slot_start = content_start + cb.end() + guard.end()
                        newline = text.find("\n", slot_start)
                        if newline >= 0 and newline < char_end:
                            slot_start = newline + 1
            if char_end <= slot_start:
                continue
            start_b = _byte_offset(text, slot_start)
            end_b = _byte_offset(text, char_end)
            start_line = text.count("\n", 0, slot_start) + 1
            end_line = max(start_line, text.count("\n", 0, char_end) + (1 if char_end > 0 else 0))
            scope = _infer_slot_scope(norm_rel, desc)
            slot_name = f"slot_{idx}"
            canonical_id = f"{norm_rel}::{scope}::{slot_name}"
            legacy_id = f"{norm_rel}#slot_{idx}"
            found.append(SlotRegion(
                slot_id=canonical_id, rel_path=norm_rel,
                start_offset=start_b, end_offset=end_b,
                start_line=start_line, end_line=end_line, description=desc,
                original_code=raw[start_b:end_b].decode("utf-8"),
                scope=scope, slot_name=slot_name, legacy_slot_id=legacy_id,
            ))
    return found


_DEFAULT_CONTEXT = (
    "DST guardrails: preserve CreateEntity/SetPristine/client early-return/Prefab and recipe framing; "
    "add components only on the master simulation; use documented component methods; keep edits inside slots."
)


def gather_graph_context(user_request: str, slots: list[SlotRegion], *, game_home=None) -> dict:
    words = " ".join([user_request, *(s.original_code for s in slots)]).lower()
    keywords = ("weapon", "armor", "food", "planardamage", "finiteuses", "locomotor", "health", "combat", "edible", "perishable")
    try:
        graph = _module("dst_graph", "dst_graph.py")
        db = graph.resolve_graph_db(game_home=game_home, auto_build=False)
        gathered: list[str] = []
        for name in keywords:
            if name in words:
                data = graph.query_component(db, name)
                if data.get("found"):
                    methods = [f"{m['member']}({m.get('params') or ''})" for m in data["methods"][:12]]
                    gathered.append(f"{name}: " + ", ".join(methods))
        q = graph.query_search(db, user_request[:120], limit=3)
        for result in q.get("results", []):
            gathered.append(f"search {result['file']}: {result.get('snippet', '')}")
        content = "\n".join(gathered)[:2500]
        return {"available": True, "context": content or _DEFAULT_CONTEXT, "db_path": str(db)}
    except Exception as exc:
        return {"available": False, "context": _DEFAULT_CONTEXT, "reason": str(exc)[:240]}


_FORBIDDEN = re.compile(r"\b(?:CreateEntity|SetPristine|Prefab|AddRecipe2)\s*\(|\bismastersim\b|\brequire\s*\(|\bos\s*\.\s*execute\b|\bio\s*\.\s*popen\b|\bloadstring\s*\(", re.I)


def validate_slot_patch(slot: SlotRegion, new_code: str) -> tuple[bool, str]:
    if not isinstance(new_code, str):
        return False, "slot code must be a string"
    if _FORBIDDEN.search(new_code):
        return False, "patch contains forbidden whole-file structure, boundary rewrite, require injection, or unsafe Lua API"
    if "TODO_EDIT_HERE" in new_code or "END_TODO_EDIT_HERE" in new_code:
        return False, "patch must contain slot code only, without boundary markers"
    return True, ""


def _parse_model_content(content: str, slots: list[SlotRegion]) -> list[dict[str, str]]:
    raw = content.strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw, re.I)
    if fenced:
        raw = fenced.group(1).strip()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        if len(slots) == 1:
            return [{"slot_id": slots[0].slot_id, "code": raw}]
        raise ValueError("model response is not valid JSON")
    patches = payload.get("patches") if isinstance(payload, dict) else None
    if not isinstance(patches, list):
        raise ValueError("JSON response must contain a patches array")
    out = []
    for item in patches:
        if not isinstance(item, dict) or not isinstance(item.get("slot_id"), str) or not isinstance(item.get("code"), str):
            raise ValueError("each patch requires string slot_id and code")
        out.append({"slot_id": item["slot_id"], "code": item["code"]})
    return out


def _atomic_write(path: Path, data: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".slot", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _apply_patches(root: Path, original_bytes: dict[Path, bytes], patches: list[tuple[SlotRegion, str]]) -> None:
    grouped: dict[Path, list[tuple[SlotRegion, str]]] = {}
    for slot, code in patches:
        target = (root / slot.rel_path).resolve()
        if root.resolve() not in target.parents:
            raise ValueError("slot path escapes mod directory")
        grouped.setdefault(target, []).append((slot, code))
    for target, entries in grouped.items():
        base = original_bytes[target]
        ordered = sorted(entries, key=lambda item: item[0].start_offset)
        current = base
        last_start = len(base) + 1
        for slot, code in sorted(entries, key=lambda item: item[0].start_offset, reverse=True):
            start, end = slot.start_offset, slot.end_offset
            if end > last_start:
                raise ValueError("overlapping slot regions are not allowed")
            current = current[:start] + code.encode("utf-8") + current[end:]
            last_start = start
        expected_parts: list[bytes] = []
        cursor = 0
        for slot, code in ordered:
            expected_parts.extend((base[cursor:slot.start_offset], code.encode("utf-8")))
            cursor = slot.end_offset
        expected_parts.append(base[cursor:])
        if current != b"".join(expected_parts):
            raise ValueError("slot replacement changed bytes outside the slot")
        _atomic_write(target, current)


def _first_lint_error(result: dict) -> str:
    issues = result.get("issues") or []
    if issues:
        item = issues[0]
        return f"{item.get('file')}:{item.get('line')} {item.get('code')}: {item.get('message')}"
    return "strict lint failed without a reported issue"


def _default_llm_fn(messages: list[dict], **kwargs) -> dict:
    hub = _module("dst_llm_hub", "dst_llm_hub.py")
    return hub.chat_completion(messages, **kwargs)


def _verify_static_lint(
    root: Path,
    slot_line_map: list[dict[str, Any]],
    *,
    game_home: str | Path | None = None,
) -> VerifyResult:
    lint = _module("dst_lint", "dst_lint.py")
    lint_result = lint.lint_target(root, game_home=game_home, strict=True)
    if lint_result.get("ok"):
        return VerifyResult(passed=True, stage="static_lint", raw=lint_result)
    issues = lint_result.get("issues") or []
    first = issues[0] if issues else {}
    file_rel = first.get("file")
    line_no = first.get("line") if isinstance(first.get("line"), int) else None
    slot_id = lookup_slot_by_line(slot_line_map, file_rel, line_no)
    return VerifyResult(
        passed=False,
        stage="static_lint",
        slot_id=slot_id,
        line_no=line_no,
        error_msg=_first_lint_error(lint_result),
        raw=lint_result,
    )


def _verify_asset_audit(
    root: Path,
    slot_line_map: list[dict[str, Any]],
    *,
    game_home: str | Path | None = None,
) -> VerifyResult:
    _ = (slot_line_map, game_home)
    audit = _module("dst_asset_audit", "dst_asset_audit.py")
    res = audit.audit_mod_assets(root)
    if res.get("ok"):
        return VerifyResult(passed=True, stage="asset_audit", raw=res)
    issues = res.get("issues") or []
    first = issues[0] if issues else {}
    err = f"{first.get('file', '-')}: {first.get('code', 'ASSET_ERROR')}: {first.get('message', 'asset audit failed')}"
    return VerifyResult(passed=False, stage="asset_audit", error_msg=err, raw=res)


def make_runtime_smoke_verifier(
    *,
    timeout: float = 60.0,
    runner_fn: Callable[..., dict[str, Any]] | None = None,
    doctor_fn: Callable[..., dict[str, Any]] | None = None,
) -> Callable[..., VerifyResult]:
    """Build a verifier that runs an isolated dedicated-server smoke test."""
    def run(root: Path, slot_line_map: list[dict[str, Any]], *, game_home=None) -> VerifyResult:
        active_runner = runner_fn
        if active_runner is None:
            runner = _module("dst_test_runner", "dst_test_runner.py")
            active_runner = runner.run_dedicated_test
        res = active_runner(root, game_home=game_home, timeout=timeout, smoke=True)
        if res.get("ok"):
            return VerifyResult(passed=True, stage="runtime_server", raw=res)

        first = res.get("first_lua_error") or {}
        smoke_report = res.get("smoke_report") or {}
        file_name = first.get("file") or first.get("path")
        line_no = first.get("line")
        if not isinstance(line_no, int):
            line_no = None
        headline = str(first.get("headline") or res.get("error") or "专用服务器冒烟测试失败")
        traceback = str(first.get("stack_traceback") or first.get("stack_trace") or "")
        inline_text = "\n".join(part for part in (headline, traceback) if part)

        diagnosis: dict[str, Any] = {}
        try:
            if doctor_fn is not None:
                diagnosis = doctor_fn(inline_text=inline_text, mod_dir=root)
            else:
                doctor = _module("dst_doctor", "dst_doctor.py")
                diagnosis = doctor.analyze(inline_text=inline_text, mod_dir=root)
        except Exception:
            diagnosis = {}

        prescription = None
        diagnoses = [d for analysis in diagnosis.get("analyses", []) for d in analysis.get("diagnoses", [])]
        if diagnoses:
            item = diagnoses[0]
            parts = [item.get(key) for key in ("plain_cause", "root_cause", "repair_template") if item.get(key)]
            prescription = "；".join(str(part).strip() for part in parts)[:700] or None
        if prescription is None:
            prescription = diagnosis.get("doctor_prescription") or diagnosis.get("prescription")

        normalized_file = str(file_name or "").replace("\\", "/")
        normalized_file = re.sub(r"^(?:\.\./)?mods/__dst_qa_[0-9a-fA-F]+_[^/]+/", "", normalized_file, flags=re.I)
        normalized_file = re.sub(r"^(?:\.\./)?mods/[^/]+/", "", normalized_file, flags=re.I)
        slot_id = lookup_slot_by_line(slot_line_map, normalized_file or None, line_no)
        smoke_error = smoke_report.get("error") or smoke_report.get("summary")
        error_msg = headline
        if smoke_error and str(smoke_error) not in error_msg:
            error_msg = f"{error_msg}: {smoke_error}"
        return VerifyResult(
            passed=False,
            stage="runtime_server",
            slot_id=slot_id,
            line_no=line_no,
            error_msg=error_msg,
            doctor_prescription=str(prescription) if prescription else None,
            raw=res,
        )
    return run


def run_slot_agent(mod_dir: Path | None = None, *, spec=None, out_dir=None, instruction: str,
                   profile_id=None, overrides=None, game_home=None, max_rounds=3,
                   max_runtime_repairs: int = 2, llm_fn=None, config_dir=None,
                   verifiers: list[Callable[..., VerifyResult]] | None = None) -> dict:
    if mod_dir is None:
        if spec is None or out_dir is None:
            raise ValueError("mod_dir or both spec and out_dir are required")
        scaffold = _module("dst_scaffold", "dst_scaffold.py")
        raw_spec = scaffold.load_spec_file(Path(spec)) if isinstance(spec, (str, os.PathLike)) else spec
        normalized = scaffold.validate_and_normalize_spec(raw_spec)
        status, result = scaffold.generate_mod(normalized, Path(out_dir), run_lint=False, game_home=str(game_home) if game_home else None)
        if status != 0:
            raise ValueError(f"scaffold generation failed: {result}")
        mod_dir = Path(out_dir)
    root = Path(mod_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(root)
    original_files: dict[Path, bytes] = {}
    for file in root.rglob("*.lua"):
        rel = file.relative_to(root)
        if file.is_symlink() or any(part.startswith(".") for part in rel.parts):
            continue
        resolved = file.resolve()
        if root not in resolved.parents:
            continue
        original_files[resolved] = resolved.read_bytes()
    slots = extract_slots(root)
    if not slots:
        raise ValueError(f"no bounded TODO_EDIT_HERE slots found under {root}")
    slots_by_id: dict[str, SlotRegion] = {}
    for slot in slots:
        slots_by_id[slot.slot_id] = slot
        if slot.legacy_slot_id:
            slots_by_id[slot.legacy_slot_id] = slot
    initial_line_map = build_slot_line_map(slots)
    graph_ctx = gather_graph_context(instruction, slots, game_home=game_home)
    call_llm = llm_fn or _default_llm_fn
    pipeline = list(verifiers) if verifiers is not None else [_verify_static_lint, _verify_asset_audit]
    rounds_log: list[dict] = []
    last_error = ""
    last_verify_results: list[dict[str, Any]] = []
    max_rounds = max(1, min(int(max_rounds), 3))
    max_runtime_repairs = max(0, int(max_runtime_repairs))
    runtime_failures = 0
    rounds_used = 0
    for round_no in range(1, max_rounds + 1):
        rounds_used = round_no
        slot_data = [{"slot_id": s.slot_id, "scope": s.scope, "description": s.description, "code": s.original_code} for s in slots]
        prompt = (
            "Return ONLY JSON exactly shaped as {\"patches\":[{\"slot_id\":\"...\",\"code\":\"...\"}]}. "
            "Code is replacement text for the indicated slot only. Never output whole files or alter surrounding structure. "
            f"DST context: {graph_ctx['context']}\nRequest: {instruction}\nSlots: {json.dumps(slot_data, ensure_ascii=False)}"
        )
        if last_error:
            prompt += f"\nPrevious round failure; fix only this: {last_error}"
        messages = [{"role": "system", "content": "You edit constrained DST Lua slots. Follow the JSON-only protocol."}, {"role": "user", "content": prompt}]
        try:
            response = call_llm(messages, profile_id=profile_id, overrides=overrides, temperature=0.2,
                                max_tokens=2048, timeout=60.0, config_dir=config_dir)
            if not isinstance(response, dict) or not response.get("ok"):
                raise ValueError((response or {}).get("error", "LLM request failed"))
            patches = _parse_model_content(str(response.get("content", "")), slots)
            if not patches:
                raise ValueError("model returned no slot patches")
            for path, data in original_files.items():
                if path.read_bytes() != data:
                    _atomic_write(path, data)
            seen: set[str] = set()
            validated: list[tuple[SlotRegion, str]] = []
            for patch in patches:
                slot = slots_by_id.get(patch["slot_id"])
                if slot is None:
                    raise ValueError(f"unknown slot_id: {patch['slot_id']}")
                if slot.slot_id in seen:
                    raise ValueError(f"duplicate slot_id: {patch['slot_id']}")
                seen.add(slot.slot_id)
                valid, reason = validate_slot_patch(slot, patch["code"])
                if not valid:
                    raise ValueError(reason)
                validated.append((slot, patch["code"]))
            _apply_patches(root, original_files, validated)
            current_line_map = build_slot_line_map(extract_slots(root))
            verify_outcomes: list[VerifyResult] = []
            lint_result: dict[str, Any] | None = None
            failed_vr: VerifyResult | None = None
            for verifier_fn in pipeline:
                vr = verifier_fn(root, current_line_map, game_home=game_home)
                verify_outcomes.append(vr)
                if vr.stage == "static_lint":
                    lint_result = vr.raw
                if not vr.passed:
                    failed_vr = vr
                    break
            last_verify_results = [v.to_dict() for v in verify_outcomes]
            if failed_vr is None:
                modified = sorted(p.relative_to(root).as_posix() for p, data in original_files.items() if p.read_bytes() != data)
                rounds_log.append({
                    "round": round_no,
                    "ok": True,
                    "modified_files": modified,
                    "verify_results": last_verify_results,
                })
                return {
                    "ok": True,
                    "status": "PASS",
                    "rounds_used": round_no,
                    "modified_files": modified,
                    "rounds_log": rounds_log,
                    "lint_result": lint_result,
                    "verify_results": last_verify_results,
                    "slot_line_map": current_line_map,
                    "graph_context": graph_ctx,
                }
            hint = f" [slot={failed_vr.slot_id}]" if failed_vr.slot_id else ""
            rx = f" | prescription: {failed_vr.doctor_prescription}" if failed_vr.doctor_prescription else ""
            last_error = f"[{failed_vr.stage}]{hint} {failed_vr.error_msg}{rx}".strip()
            rounds_log.append({
                "round": round_no,
                "ok": False,
                "stage": failed_vr.stage,
                "slot_id": failed_vr.slot_id,
                "error": last_error,
                "lint_result": lint_result,
                "verify_results": last_verify_results,
            })
            if failed_vr.stage == "runtime_server":
                runtime_failures += 1
                if runtime_failures > max_runtime_repairs:
                    last_error = f"{last_error} (runtime repair limit exceeded: {max_runtime_repairs})"
                    break
        except Exception as exc:
            last_error = str(exc)
            rounds_log.append({"round": round_no, "ok": False, "error": last_error})
    for path, data in original_files.items():
        if path.read_bytes() == data:
            continue
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".rollback", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
    lint_result = None
    try:
        lint_result = _module("dst_lint", "dst_lint.py").lint_target(root, game_home=game_home, strict=True)
    except Exception:
        pass
    return {
        "ok": False,
        "status": "NEEDS_REVIEW",
        "rounds_used": rounds_used,
        "modified_files": [],
        "rounds_log": rounds_log,
        "last_error": last_error,
        "lint_result": lint_result,
        "verify_results": last_verify_results,
        "slot_line_map": initial_line_map,
        "graph_context": graph_ctx,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Constrained DST TODO slot AI repair")
    parser.add_argument("--mod-dir")
    parser.add_argument("--spec")
    parser.add_argument("--out-dir")
    parser.add_argument("--instruction", required=True)
    parser.add_argument("--profile")
    parser.add_argument("--max-rounds", type=int, default=3)
    parser.add_argument("--game-home")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = run_slot_agent(args.mod_dir, spec=args.spec, out_dir=args.out_dir, instruction=args.instruction,
                                profile_id=args.profile, game_home=args.game_home, max_rounds=args.max_rounds)
    except Exception as exc:
        result = {"ok": False, "status": "UNKNOWN", "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else f"{result.get('status')}: {result.get('last_error', result.get('error', ''))}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

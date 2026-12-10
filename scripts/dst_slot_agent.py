#!/usr/bin/env python3
"""Constrained TODO slot editing and lint-guided DST Lua repair."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any, Callable, Sequence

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
    if lint_result.get("status") == "UNKNOWN":
        return VerifyResult(passed=False, stage="static_lint", error_msg=lint_result.get("hint") or lint_result.get("code", "lint result unknown"), raw=lint_result)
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
    unknown_lint = False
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
                if vr.stage == "static_lint":
                    lint_result = vr.raw
                    if vr.raw.get("status") == "UNKNOWN":
                        unknown_lint = True
                        vr = VerifyResult(passed=False, stage=vr.stage, slot_id=vr.slot_id, line_no=vr.line_no,
                                          error_msg=vr.error_msg or vr.raw.get("hint") or vr.raw.get("code", "lint result unknown"), raw=vr.raw)
                verify_outcomes.append(vr)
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
            if unknown_lint:
                break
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
        "status": "UNKNOWN" if unknown_lint else "NEEDS_REVIEW",
        **({"code": "SYNTAX_BACKEND_UNAVAILABLE", "hint": (lint_result or {}).get("hint", "install lupa or luac to enable strict Lua syntax verification")} if unknown_lint else {}),
        "rounds_used": rounds_used,
        "modified_files": [],
        "rounds_log": rounds_log,
        "last_error": last_error,
        "lint_result": lint_result,
        "verify_results": last_verify_results,
        "slot_line_map": initial_line_map,
        "graph_context": graph_ctx,
    }


@dataclass(frozen=True, slots=True)
class FeatureModuleSlot:
    feature_id: str
    rel_path: str
    code: str
    line_count: int
    byte_size: int


def _feature_file_matches(file_name: Any, rel_path: str) -> bool:
    value = str(file_name or "").replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value == rel_path or value.endswith("/" + rel_path)


def discover_feature_modules(mod_dir: Path) -> list[FeatureModuleSlot]:
    root = Path(mod_dir).resolve()
    module_dir = root / "scripts" / "modules"
    if not module_dir.is_dir():
        return []
    found = []
    for path in sorted(module_dir.glob("*.lua"), key=lambda p: p.relative_to(root).as_posix()):
        if path.is_symlink() or root not in path.resolve().parents:
            continue
        try:
            raw = path.read_bytes()
            code = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = path.relative_to(root).as_posix()
        found.append(FeatureModuleSlot(path.stem, rel, code, len(code.splitlines()), len(raw)))
    return found


def inject_honest_header(module_path: Path, components: Sequence[str] = (), *, events: Sequence[str] = (),
                         dynamic_refs: Sequence[str] = (), game_home=None, db_path=None) -> str:
    graph = _module("dst_graph", "dst_graph.py")
    header = graph.build_honest_locator_header(components, events=events, dynamic_refs=dynamic_refs,
                                               game_home=game_home, db_path=db_path)
    path = Path(module_path)
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    newline = "\r\n" if b"\r\n" in raw else "\n"
    header = header.replace("\n", newline)
    pattern = re.compile(r"(?ms)^-- \[DST_HONEST_LOCATOR_BEGIN\][^\n]*(?:\r?\n).*?^-- \[DST_HONEST_LOCATOR_END\][^\n]*(?:\r?\n|$)")
    matches = list(pattern.finditer(text))
    if matches:
        pieces = []
        cursor = 0
        for index, match in enumerate(matches):
            pieces.append(text[cursor:match.start()])
            if index == 0:
                pieces.append(header.rstrip("\r\n") + newline)
            cursor = match.end()
        pieces.append(text[cursor:])
        text = "".join(pieces)
    else:
        text = header.rstrip("\r\n") + newline * 2 + text.lstrip("\r\n")
    _atomic_write(path, text.encode("utf-8"))
    return text


def _module_error_slice(item: dict[str, Any], rel_path: str) -> dict[str, Any] | None:
    if not _feature_file_matches(item.get("file"), rel_path):
        return None
    result = {key: item[key] for key in ("code", "severity", "file", "line", "message", "suggestion") if key in item}
    for key in ("safe_fix_candidates", "candidates"):
        candidates = item.get(key)
        if not isinstance(candidates, list):
            continue
        kept = [candidate for candidate in candidates if not isinstance(candidate, dict) or
                not (candidate.get("file") or candidate.get("rel_path") or candidate.get("path")) or
                _feature_file_matches(candidate.get("file") or candidate.get("rel_path") or candidate.get("path"), rel_path)][:3]
        if kept:
            result[key] = kept
    return result


def build_single_module_retry_prompt(target: FeatureModuleSlot, findings: Sequence[dict[str, Any]], *,
                                     all_modules: Sequence[FeatureModuleSlot] = (), max_findings: int = 3) -> dict[str, Any]:
    limit = max(0, min(3, int(max_findings)))
    used = [value for item in findings if (value := _module_error_slice(item, target.rel_path)) is not None][:limit]
    task = "Repair only the target Lua module. Return JSON with code, or patches containing feature_id and code."
    payload = {"task": task, "feature_id": target.feature_id, "rel_path": target.rel_path,
               "code": target.code, "findings": used}
    prompt = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    modules = list(all_modules) or [target]
    if not any(module.rel_path == target.rel_path for module in modules):
        modules.append(target)
    whole_findings = []
    for module in modules:
        slices = [value for item in findings if (value := _module_error_slice(item, module.rel_path)) is not None][:limit]
        whole_findings.extend(slices)
    whole_payload = {"task": task, "modules": [{"feature_id": m.feature_id, "rel_path": m.rel_path, "code": m.code} for m in modules],
                     "findings": whole_findings}
    whole_bytes = len(json.dumps(whole_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return {"feature_id": target.feature_id, "rel_path": target.rel_path, "prompt": prompt,
            "prompt_bytes": len(prompt.encode("utf-8")), "whole_pack_prompt_bytes": whole_bytes,
            "included_files": [target.rel_path],
            "excluded_files": [m.rel_path for m in all_modules if m.rel_path != target.rel_path],
            "findings_used": used}


def attribute_findings_to_modules(modules: Sequence[FeatureModuleSlot], findings: Sequence[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    attributed = {module.feature_id: [] for module in modules}
    for item in findings:
        for module in modules:
            if _feature_file_matches(item.get("file"), module.rel_path):
                attributed[module.feature_id].append(item)
                break
    return attributed


def _parse_feature_code(response: Any, feature_id: str) -> str:
    value = response.get("content") if isinstance(response, dict) and "content" in response else response
    if isinstance(response, dict) and response.get("ok") is False:
        raise ValueError(str(response.get("error") or "LLM request failed"))
    if isinstance(value, dict):
        payload = value
    elif isinstance(value, str):
        raw = value.strip()
        fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw, re.I)
        candidate = fenced.group(1).strip() if fenced else raw
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            lua_fence = re.search(r"```lua\s*([\s\S]*?)```", raw, re.I)
            if not lua_fence:
                raise ValueError("LLM response must be JSON or a Lua code fence")
            code = lua_fence.group(1)
            if not code.strip():
                raise ValueError("LLM returned empty module code")
            return code
    else:
        raise ValueError("LLM response has no module code")
    if isinstance(payload, dict) and isinstance(payload.get("code"), str):
        code = payload["code"]
    else:
        patches = payload.get("patches") if isinstance(payload, dict) else None
        patch = next((p for p in patches or [] if isinstance(p, dict) and p.get("feature_id") == feature_id), None)
        if patch is None or not isinstance(patch.get("code"), str):
            raise ValueError("JSON response must contain code for the requested feature_id")
        code = patch["code"]
    if not code.strip():
        raise ValueError("LLM returned empty module code")
    return code


def _verify_feature_file(mod_dir: Path, feature_id: str, verifier=None) -> tuple[bool, str]:
    if verifier is not None:
        result = verifier(mod_dir, feature_id)
        if isinstance(result, dict):
            if result.get("status") == "UNKNOWN":
                return False, str(result.get("code") or result.get("hint") or "verification result unknown")
            return bool(result.get("ok", result.get("passed", False))), str(result.get("error", "verification failed"))
        if hasattr(result, "passed"):
            raw = getattr(result, "raw", {})
            if getattr(result, "status", None) == "UNKNOWN" or isinstance(raw, dict) and raw.get("status") == "UNKNOWN":
                return False, str(raw.get("code", "verification result unknown"))
            return bool(result.passed), str(getattr(result, "error_msg", "verification failed"))
        return result is not False, "verification failed"
    lint = _module("dst_lint", "dst_lint.py")
    result = lint.lint_target(mod_dir, strict=True)
    if result.get("status") == "UNKNOWN":
        return False, str(result.get("code") or result.get("hint") or "verification result unknown")
    rel_path = f"scripts/modules/{feature_id}.lua"
    issues = [item for item in result.get("issues", []) if _feature_file_matches(item.get("file"), rel_path)
              and item.get("severity", "error") == "error"]
    if issues:
        first = issues[0]
        return False, f"{first.get('code', 'LINT_ERROR')}: {first.get('message', 'module lint failed')}"
    return True, ""


def _call_telemetry(slot_id: str, response: Any, wall_ms: int, prompt_bytes: int) -> dict[str, Any]:
    usage = response.get("usage", {}) if isinstance(response, dict) and isinstance(response.get("usage"), dict) else {}
    return {
        "slot_id": slot_id, "prompt_bytes": int(prompt_bytes), "wall_ms": int(wall_ms),
        "input_tokens": int(usage.get("input_tokens", usage.get("prompt_tokens", response.get("input_tokens", 0) if isinstance(response, dict) else 0))),
        "output_tokens": int(usage.get("output_tokens", usage.get("completion_tokens", response.get("output_tokens", 0) if isinstance(response, dict) else 0))),
    }


def repair_feature_module(mod_dir: Path, feature_id: str, findings: Sequence[dict[str, Any]], *, llm_fn,
                          max_retries: int = 2, verifier=None, all_modules=None, profile_id=None,
                          overrides=None, config_dir=None, instruction: str = "") -> dict[str, Any]:
    root = Path(mod_dir).resolve()
    if not feature_id or Path(feature_id).name != feature_id or feature_id in (".", ".."):
        raise ValueError("invalid feature_id")
    rel_path = f"scripts/modules/{feature_id}.lua"
    path = root / rel_path
    if path.is_symlink() or root not in path.resolve().parents or not path.is_file():
        raise FileNotFoundError(path)
    original = path.read_bytes()
    originals = list(all_modules or discover_feature_modules(root))
    attempts = min(3, max(1, max(0, int(max_retries)) + 1))
    prompt_bytes, llm_calls, active_findings, last_error = 0, [], list(findings), ""
    for attempt in range(1, attempts + 1):
        current_code = path.read_text(encoding="utf-8")
        target = FeatureModuleSlot(feature_id, rel_path, current_code, len(current_code.splitlines()), len(current_code.encode("utf-8")))
        prompt_data = build_single_module_retry_prompt(target, active_findings, all_modules=originals)
        prompt_text = f"Task: {instruction}\n{prompt_data['prompt']}" if instruction else prompt_data["prompt"]
        p_bytes = len(prompt_text.encode("utf-8"))
        prompt_bytes += p_bytes
        try:
            messages = [{"role": "system", "content": "Return only a JSON module repair response."},
                        {"role": "user", "content": prompt_text}]
            t0 = time.monotonic()
            response = llm_fn(messages, slot_id=feature_id, profile_id=profile_id, overrides=overrides, config_dir=config_dir,
                              temperature=0.2, max_tokens=2048, timeout=60.0)
            llm_calls.append(_call_telemetry(feature_id, response, int((time.monotonic() - t0) * 1000), p_bytes))
            code = _parse_feature_code(response, feature_id)
            syntax = _module("dst_lint", "dst_lint.py").LuaSyntaxChecker().check(code, rel_path)
            if not syntax.ok:
                raise ValueError(f"LUA_SYNTAX_ERROR line {syntax.line}: {syntax.error}")
            _atomic_write(path, code.encode("utf-8"))
            passed, reason = _verify_feature_file(root, feature_id, verifier)
            if passed:
                return {"feature_id": feature_id, "rel_path": rel_path, "status": "PASS", "ok": True,
                        "attempts": attempt, "prompt_bytes": prompt_bytes, "llm_calls": llm_calls, "code": code}
            if "SYNTAX_BACKEND_UNAVAILABLE" in reason:
                last_error = reason
                break
            raise ValueError(reason)
        except Exception as exc:
            last_error = str(exc)
            active_findings.insert(0, {"file": rel_path, "code": "FEATURE_MODULE_REPAIR_ERROR", "severity": "error",
                                       "line": 1, "message": last_error})
    _atomic_write(path, original)
    unknown = "SYNTAX_BACKEND_UNAVAILABLE" in last_error
    return {"feature_id": feature_id, "rel_path": rel_path, "status": "UNKNOWN" if unknown else "FAIL", "ok": False,
            "code": "SYNTAX_BACKEND_UNAVAILABLE" if unknown else "FEATURE_MODULE_REPAIR_FAILED",
            "attempts": attempts, "prompt_bytes": prompt_bytes, "llm_calls": llm_calls, "error": last_error}


def run_feature_slot_repairs(mod_dir: Path, findings: Sequence[dict[str, Any]], *, llm_fn,
                             max_retries_per_slot: int = 2, max_workers: int = 3, verifier=None, run_store=None,
                             run_id=None, feature_instructions: dict[str, str] | None = None, **llm_kwargs) -> dict[str, Any]:
    root = Path(mod_dir).resolve()
    modules = discover_feature_modules(root)
    attributed = attribute_findings_to_modules(modules, findings)
    if feature_instructions:
        affected = [m for m in modules if m.feature_id in feature_instructions]
    else:
        affected = [m for m in modules if attributed[m.feature_id]]
    whole_bytes = (build_single_module_retry_prompt(modules[0], findings, all_modules=modules)["whole_pack_prompt_bytes"]
                   if modules else 0)
    base_kwargs = dict(llm_kwargs)
    def call_llm(messages, **kwargs):
        return llm_fn(messages, **{**base_kwargs, **kwargs})
    def _run_one(module: FeatureModuleSlot) -> tuple[str, dict[str, Any]]:
        instr = (feature_instructions or {}).get(module.feature_id, "")
        res = repair_feature_module(root, module.feature_id, attributed.get(module.feature_id, []), llm_fn=call_llm,
                                    max_retries=max_retries_per_slot, verifier=verifier, all_modules=modules,
                                    profile_id=llm_kwargs.get("profile_id"), overrides=llm_kwargs.get("overrides"),
                                    config_dir=llm_kwargs.get("config_dir"), instruction=instr)
        return module.feature_id, res
    workers = max(1, min(int(max_workers), len(affected))) if affected else 1
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            repairs = dict(pool.map(_run_one, affected))
    else:
        repairs = dict(_run_one(m) for m in affected)
    per_slot_prompt_bytes = {fid: int(r.get("prompt_bytes", 0)) for fid, r in repairs.items()}
    llm_calls = [c for r in repairs.values() for c in r.get("llm_calls", [])]
    serial_rounds = max((int(r.get("attempts", 0)) for r in repairs.values()), default=0)
    is_fill = bool(feature_instructions)
    slots_filled = len(affected) if is_fill else 0
    slots_retried = sum(1 for r in repairs.values() if int(r.get("attempts", 0)) > 1) if is_fill else len(affected)
    telemetry = {
        "slots_total": len(modules), "slots_filled": slots_filled, "slots_retried": slots_retried,
        "serial_wall_rounds": serial_rounds, "llm_api_calls_total": len(llm_calls),
        "per_slot_prompt_bytes": per_slot_prompt_bytes, "llm_calls": llm_calls,
    }
    if run_store is not None:
        if run_id is None:
            run_id = _module("dst_envelope", "dst_envelope.py").RunStore.create_run_id()
        run_store.save_telemetry(run_id, telemetry)
    total_prompt_bytes = sum(per_slot_prompt_bytes.values())
    failed = [result for result in repairs.values() if not result["ok"]]
    unknown = any(result.get("status") == "UNKNOWN" for result in repairs.values())
    status = "FAIL" if any(result.get("status") == "FAIL" for result in failed) else "UNKNOWN" if unknown else ("PASS" if affected or not findings else "UNKNOWN")
    code = "FEATURE_SLOT_REPAIR_FAILED" if status == "FAIL" else "SYNTAX_BACKEND_UNAVAILABLE" if unknown else "OK"
    return _module("dst_envelope", "dst_envelope.py").make_envelope(
        tool="dst_feature_slot_repairs", status=status, code=code,
        summary=f"Processed {len(affected)} of {len(modules)} feature modules (workers={workers}).", workspace=root,
        run_id=run_id, findings=findings, artifacts={"repairs": repairs},
        metrics={**telemetry, "prompt_bytes_total": total_prompt_bytes, "whole_pack_prompt_bytes": whole_bytes,
                 "prompt_bytes_saved": whole_bytes - total_prompt_bytes})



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

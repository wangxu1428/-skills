#!/usr/bin/env python3
"""Compare whole-file Lua generation with constrained DST slot generation."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

PROMPTS = [
    ("tweak", "Make the campfire burn 20% longer and keep the existing recipe."),
    ("tweak", "Reduce the pig house build cost a little without changing its name."),
    ("tweak", "Let the backpack stack to 2 while preserving normal inventory behavior."),
    ("weapon", "Add a balanced spear that deals 42 damage and uses the vanilla spear recipe."),
    ("weapon", "Create a boomerang that costs fewer materials but keeps its return behavior."),
    ("weapon", "Make a frost blade with modest damage and a limited number of uses."),
    ("armor", "Add light armor with 70% absorption and moderate durability."),
    ("armor", "Make a leaf poncho protect from rain and lose durability slowly."),
    ("armor", "Create a sturdy helmet that reduces incoming damage by about half."),
    ("food", "Add a filling berry tart that spoils after a few days."),
    ("food", "Make cooked mushrooms restore a little health and sanity."),
    ("food", "Create a simple fish stew with balanced hunger and health values."),
    ("structure", "Add a small storage chest with 8 slots and a clear recipe."),
    ("structure", "Make a decorative garden lantern that can be fueled."),
    ("structure", "Create a sturdy stone wall segment with modest health."),
    ("buff", "Add a tonic that grants a short speed boost when consumed."),
    ("buff", "Make a meal buff that improves insulation for one in-game day."),
    ("buff", "Add a temporary night vision effect with a clear expiration."),
    ("follower", "Create a little bird follower that stays near its owner."),
    ("follower", "Make a beefalo companion follow its bonded player more closely."),
    ("follower", "Add a harmless shadow pet with a short follow distance."),
    ("character", "Create a survivor with slightly higher hunger and lower health."),
    ("character", "Add a character who starts with a reusable garden tool."),
    ("character", "Make a careful explorer who gathers a little faster."),
]


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot import {filename}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _slot_fixture(template: str, constrained: bool) -> str:
    key = re.sub(r"[^a-z0-9_]", "_", template)
    if constrained:
        return f"    inst._modstudio_{key}_tuning = 1\n"
    # Simulates common free-form full-file output mistakes while keeping Lua parseable.
    return (
        f"    GLOBAL._modstudio_{key}_tuning = 1\n"
        "    inst:AddComponent(\"health\")\n"
        "    __STRICT = true\n"
    )


def _write_fixture(root: Path, template: str, code: str, *, whole_file: bool, profile_output: bool = False) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "modinfo.lua").write_text(
        'name = "Guardrail benchmark"\nauthor = "DST Mod Studio benchmark"\nversion = "1.0.0"\n'
        "api_version = 10\ndst_compatible = true\nclient_only_mod = false\n"
        "all_clients_require_mod = false\n",
        encoding="utf-8",
    )
    prefab = root / "scripts" / "prefabs" / "benchmark.lua"
    prefab.parent.mkdir(parents=True, exist_ok=True)
    prefab.write_text(
        "local function fn()\n"
        "    local inst = CreateEntity()\n"
        "    inst.entity:SetPristine()\n"
        "    if not TheWorld.ismastersim then\n"
        "        return inst\n"
        "    end\n"
        "    -- TODO_EDIT_HERE: constrained slot\n"
        f"{code}"
        "    return inst\nend\n"
        'return Prefab("benchmark_' + template + '", fn)\n',
        encoding="utf-8",
    )
    if whole_file:
        freeform_file = root / "scripts" / "prefabs" / "freeform_output.lua"
        if profile_output or "return Prefab" in code:
            freeform_file.write_text(code, encoding="utf-8")
        else:
            # Deterministic whole-file pitfalls used by offline mock mode.
            freeform_file.write_text(
                "local function fn()\nlocal inst = CreateEntity()\ninst:AddComponent(\"health\")\n"
                "GLOBAL._modstudio_value = 1\n__STRICT = true\nreturn inst\nend\n"
                'return Prefab("freeform", fn)\n',
                encoding="utf-8",
            )
        if not profile_output and "return Prefab" not in code:
            assets = root / "images" / "inventoryimages"
            assets.mkdir(parents=True, exist_ok=True)
            (assets / "benchmark.xml").write_text("<Atlas><invalid", encoding="utf-8")


def _llm_code(profile_id: str, prompt: str, constrained: bool) -> str:
    hub = _load("dst_llm_hub", "dst_llm_hub.py")
    instruction = (
        "Return only Lua code for one bounded TODO_EDIT_HERE slot. Preserve all surrounding code, "
        "do not use GLOBAL or __STRICT, and keep server component access behind ismastersim.\n"
        if constrained else
        "Write the complete Lua prefab file requested below.\n"
    )
    result = hub.chat_completion(
        [{"role": "system", "content": "You generate Don't Starve Together mod Lua."},
         {"role": "user", "content": instruction + prompt}],
        profile_id=profile_id,
    )
    if not result.get("ok"):
        raise RuntimeError(f"LLM request failed: {result.get('error', 'unknown error')}")
    content = str(result.get("content", "")).strip()
    fenced = re.search(r"```(?:lua)?\s*([\s\S]*?)```", content, re.I)
    return fenced.group(1).strip() + "\n" if fenced else content + "\n"


def _score_candidate(lint_mod, audit_mod, name: str, cases: list[tuple[str, str, str]], *, smoke: bool) -> dict[str, Any]:
    totals = {"passed": 0, "strict_lint_errors": 0, "global_strict_violations": 0,
              "ismastersim_violations": 0, "asset_issues": 0, "smoke_passed": 0,
              "smoke_attempted": 0}
    details = []
    with tempfile.TemporaryDirectory(prefix="dst_bench_") as temp_dir:
        base = Path(temp_dir)
        for index, (template, code, kind) in enumerate(cases):
            mod_root = base / f"{name.lower().replace(' ', '_')}_{index:02d}"
            whole_file = kind in {"whole_file", "live_whole_file"}
            fixture_code = "    inst._modstudio_live_baseline = true\n" if kind == "live_whole_file" else code
            _write_fixture(mod_root, template, fixture_code, whole_file=whole_file,
                           profile_output=(kind == "live_whole_file"))
            lint = lint_mod.lint_target(mod_root, strict=True)
            audit = audit_mod.audit_mod_assets(mod_root)
            issues = lint.get("issues", [])
            lint_errors = sum(1 for issue in issues if issue.get("severity") in {"error", "warning"})
            strict_globals = sum(1 for issue in issues if issue.get("code", "").startswith("STRICT_GLOBAL"))
            side_violations = sum(1 for issue in issues if issue.get("code") == "MISSING_ISMASTERSIM_GUARD")
            asset_count = len(audit.get("issues", []))
            totals["strict_lint_errors"] += lint_errors
            totals["global_strict_violations"] += strict_globals
            totals["ismastersim_violations"] += side_violations
            totals["asset_issues"] += asset_count
            passed = bool(lint.get("ok") and audit.get("ok"))
            totals["passed"] += int(passed)
            detail = {"template": template, "prompt": PROMPTS[index][1], "passed": passed,
                      "strict_lint_errors": lint_errors, "global_strict_violations": strict_globals,
                      "ismastersim_violations": side_violations, "asset_issues": asset_count}
            if smoke:
                runner = _load("dst_test_runner", "dst_test_runner.py")
                smoke_result = runner.run_dedicated_test(mod_root, timeout=30.0, smoke=True)
                totals["smoke_attempted"] += 1
                totals["smoke_passed"] += int(bool(smoke_result.get("ok")))
                detail["smoke_ok"] = bool(smoke_result.get("ok"))
                detail["smoke_status"] = smoke_result.get("status")
            details.append(detail)
    totals["samples"] = len(cases)
    totals["pass_rate"] = round(totals["passed"] / len(cases), 4) if cases else 0.0
    if totals["smoke_attempted"]:
        totals["smoke_pass_rate"] = round(totals["smoke_passed"] / totals["smoke_attempted"], 4)
    return {"name": name, **totals, "details": details}


def _markdown(result: dict[str, Any]) -> str:
    rows = ["| 生成方式 | 通过率 | 严格 lint 错误 | GLOBAL / __STRICT 违规 | ismastersim 违规 | 资源问题 |",
            "|---|---:|---:|---:|---:|---:|"]
    for candidate in result["candidates"]:
        rows.append("| {name} | {passed}/{samples} ({rate:.1%}) | {lint} | {global_} | {side} | {assets} |".format(
            name=candidate["name"], passed=candidate["passed"], samples=candidate["samples"],
            rate=candidate["pass_rate"], lint=candidate["strict_lint_errors"],
            global_=candidate["global_strict_violations"], side=candidate["ismastersim_violations"],
            assets=candidate["asset_issues"]))
    return "\n".join(["# DST Mod Studio Guardrail Benchmark", "", f"Mode: `{result['mode']}` · Samples: {result['samples']}", "", *rows])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="Run deterministic offline fixtures")
    parser.add_argument("--profile", help="Evaluate generated Lua using a dst_llm_hub profile")
    parser.add_argument("--smoke", action="store_true", help="Also score each sample with a dedicated server")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="Emit JSON")
    output.add_argument("--markdown", action="store_true", help="Emit a Markdown comparison table")
    args = parser.parse_args(argv)
    if not args.mock and not args.profile:
        parser.error("choose --mock or --profile <id>")
    try:
        lint_mod = _load("dst_lint", "dst_lint.py")
        audit_mod = _load("dst_asset_audit", "dst_asset_audit.py")
        bare_cases = []
        constrained_cases = []
        for index, (template, prompt) in enumerate(PROMPTS):
            if args.profile:
                bare = _llm_code(args.profile, prompt, False)
                constrained = _llm_code(args.profile, prompt, True)
                bare_kind = "live_whole_file"
                constrained_kind = "slot"
            else:
                bare = _slot_fixture(template, False)
                constrained = _slot_fixture(template, True)
                bare_kind = "whole_file"
                constrained_kind = "slot"
            bare_cases.append((template, bare, bare_kind))
            constrained_cases.append((template, constrained, constrained_kind))
        candidates = [
            _score_candidate(lint_mod, audit_mod, "Bare AI Whole-File", bare_cases, smoke=args.smoke),
            _score_candidate(lint_mod, audit_mod, "DST Mod Studio Constrained Slots", constrained_cases, smoke=args.smoke),
        ]
        result = {"mode": "profile" if args.profile else "mock", "profile": args.profile,
                  "samples": len(PROMPTS), "candidates": candidates}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(_markdown(result))
        return 0
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"Benchmark failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

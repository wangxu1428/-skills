#!/usr/bin/env python3
"""Wave 3 closed-book concurrent live LLM benchmark (Candidate: Sol, Examiner: Astra)."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dst_client_live
import dst_envelope
import dst_slot_agent
import dst_spec_compiler
import dst_transact

API_BASE_URL = "https://api.codekey.ai/v1/responses"
CANDIDATE_MODEL = "gpt-6.2-sol"
EXAMINER_MODEL = "gpt-6.2-astra"

FIXED_BENCHMARK_CONTRACT = """
Fixed Benchmark Contract: dst-studio-15item-station-container-buffhud-v1
Build an original, multiplayer-safe Don't Starve Together (DST) mod meeting ALL requirements:
1. Mod Metadata: valid snake_case mod_id (e.g. "starforge_codex"), name, version "1.0.0", author.
2. 15 Original Items (categorized with distinct recipes/stats/descriptions):
   - 3 materials (kind: "item")
   - 4 equippable medals/charms (kind: "medal", equipslot: "neck")
   - 3 weapons/tools (kind: "weapon", equipslot: "hands")
   - 2 armor/headgear (kind: "equippable", equipslot: "head" or "body")
   - 2 consumables/food (kind: "food")
   - 1 deployable shrine/structure (kind: "structure")
   Note: vanilla visuals are automatically assigned by the compiler from kind and equipslot (do NOT specify visual/atlas/image).
3. 1 Custom Crafting Station (stations[0]): deployable prototyper station with valid vanilla tech (e.g. SCIENCE_TWO) and workable hammering.
4. 1 Custom Container (containers[0]): 4x3 (12 slots) container with dual-side safe itemtestfn filters (allowed_tags/disallowed_tags/allowed_prefabs ONLY; NEVER access .components inside itemtestfn).
5. 1 Networked Buff HUD (buff_huds[0]): net_ushortint synced buff countdown HUD badge.
6. 1 Mod RPC (rpcs[0]): server-side Mod RPC handler registered under mod_id namespace with handler_feature pointing to "ember_ward_aura" and buff_trigger {"name": "ember_ward", "duration": 20} so invoking the RPC triggers real server-side logic AND calls BuffHud.Apply to jump the net_ushortint value from 0 to >0.
7. 3 Feature Modules (features[0..2]) wired to REAL game targets via attach_target (NO island CLASSIFIED prefabs, NO empty AttachServer stubs!):
   - Feature 1 ("ember_ward_aura", attach_target: "player", components: ["health"], events: ["onremove"]): runs on players; registers a safe periodic task (DoPeriodicTask) that checks inst:IsValid(), increments ward charges, safely restores/clears any health modifier on "onremove", and exports M.OnRPC(player, ...) calling BuffHud.Apply + updating state.
   - Feature 2 ("station_lid_cycle", attach_target: "station", components: ["prototyper", "workable"], events: ["onopen", "onclose", "onremove"]): wired directly into the custom crafting station prefab; tracks open/close state with a delayed DoTaskInTime reset timer, cancels timer and removes ALL event callbacks (including its own onremove callback) cleanly on "onremove", nil-checks dynamic event payloads.
   - Feature 3 ("combat_spark_proc", attach_target: "item:<one_of_your_weapon_ids>", components: ["combat", "health"], events: ["equipped", "unequipped", "onhitother", "attacked", "onremove"]): wired directly onto one generated weapon via AddPrefabPostInit; listens for equipped/unequipped on the weapon, attaches onhitother/attacked callbacks to the equipped owner (including an already-equipped inventoryitem.owner during AttachServer), validates data is a table with non-nil target/attacker, enforces a 1.0s GetTime() cooldown, increments inst._spark_procs, applies BuffHud.Apply(owner, 'combat_spark', 12) for a valid owner, and removes owner and weapon callbacks on onremove.
8. Enable generate_scenario = true so automated server scenario verification covers all 17 real prefabs (15 items + 1 station + 1 container), container dual-branch itemtestfn, real entity feature wiring, and real RPC -> BuffHud.Apply netvar 0 -> >0 jump.
""".strip()

COMPACT_SPEC_SCHEMA_GUIDE = """
Compact dst_spec_compiler JSON Schema (strict allowlist; NO unknown keys):
Top-level keys ONLY:
  mod_id (^[a-z][a-z0-9_]{2,31}$), name (str), version (str), author (str), description (str),
  all_clients_require_mod (bool), client_only_mod (bool), generate_scenario (bool),
  items (list of 15 dicts), stations (list), containers (list), buff_huds (list),
  features (list), rpcs (list), replicables (list of str).
Item schema (items[] — strict keys ONLY):
  Common keys: id (snake_case), kind ("item"|"equippable"|"weapon"|"medal"|"food"|"structure"),
    name_en, name_zh, desc_en, desc_zh, recipe_desc_en, recipe_desc_zh, tags (list of lowercase snake_case str),
    recipe: {ingredients: [{item: str, count: int}], tech: "NONE"|"SCIENCE_ONE"|"SCIENCE_TWO"|"MAGIC_TWO", filter: "REFINE"|"WEAPONS"|"ARMOUR"|"MAGIC"|"COOKING"|"STRUCTURES"}.
  Kind-specific keys ONLY:
    - item / structure: common keys ONLY (NO extra stat keys).
    - equippable / medal: uses (num), equipslot ("hands"|"head"|"body"|"neck"), passive_speed_mult (num), passive_damage_mult (num).
    - weapon: damage (num), uses (num), equipslot ("hands"), passive_speed_mult (num), passive_damage_mult (num).
    - food: hunger (num), health (num), sanity (num), foodtype ("GENERIC"|"MEAT"|"VEGGIE"|"SEEDS"|"ROUGHAGE"), perishtime (num).
  FORBIDDEN on items: stacksize, visual, armor_hp, absorb.
Station schema (stations[] — strict keys ONLY):
  id (snake_case), title (str), title_en (str), title_zh (str), tech ("SCIENCE_ONE"|"SCIENCE_TWO"|"MAGIC_TWO"|"MAGIC_THREE"), description (str).
Container schema (containers[] — strict keys ONLY):
  id (snake_case), title (str), columns (int 1..12), rows (int 1..12),
  allowed_tags (list of snake_case str), disallowed_tags (list of snake_case str), allowed_prefabs (list of snake_case str).
  NEVER include ".components" anywhere in container rules.
Buff HUD schema (buff_huds[] — strict keys ONLY):
  id (snake_case), title (str), duration (positive number), position ([x, y]).
Feature schema (features[] — strict keys ONLY):
  id (snake_case), title (str), attach_target ("player"|"station"|"container"|"item:<item_id>"),
  components (list of str), events (list of str), dynamic_refs (list of str, optional), description (str). (Omit body_lua in Round 1; filled in Round 2!)
RPC schema (rpcs[] — strict keys ONLY):
  id (snake_case), namespace (str, match mod_id), name (str), scope ("server"|"client"|"shard"),
  handler_feature (str, matching a feature id), buff_trigger ({name: str, duration: positive_num}).
Return ONLY valid JSON (no markdown fences, no commentary).
""".strip()

FEATURE_SPECS_ROUND2 = {
    "ember_ward_aura": (
        "Implement real DST server-side logic in scripts/modules/ember_ward_aura.lua (keep the honest locator header and Bound attach_target comment intact). "
        "This module is wired to attach_target='player'. In M.AttachServer(inst): guard inst ~= nil and inst:IsValid(), initialize inst._ward_charges = 0 and inst._ward_rpc_hits = 0, "
        "start a DoPeriodicTask(1.5, ...) checking inst:IsValid() and incrementing inst._ward_charges (capped at 10); on 'onremove' cancel the task, remove its own onremove callback, "
        "and clear state cleanly (zero residual effects). Also export M.OnRPC(player, ...) that checks player ~= nil and player:IsValid(), increments player._ward_rpc_hits, "
        "and calls BuffHud.Apply(player, 'ember_ward', 20) using the exposed BuffHud helper path shown in the header comment! Export M.GetCharges(inst) and M.GetRpcHits(inst). "
        "Keep M.AttachClient(inst) client-safe (zero .components access). Return ONLY JSON {\"code\": \"<full lua file>\"}."
    ),
    "station_lid_cycle": (
        "Implement real DST server-side logic in scripts/modules/station_lid_cycle.lua (keep the honest locator header and Bound attach_target comment intact). "
        "This module is wired directly into the crafting station prefab (attach_target='station'). In M.AttachServer(inst): guard inst ~= nil and inst:IsValid(), "
        "initialize inst._lid_state = 'closed' and inst._lid_task = nil; listen to 'onopen' and 'onclose' (strict nil-checks on dynamic event data) to update inst._lid_state "
        "and schedule a DoTaskInTime(2.0, ...) reset timer after cancelling any previous timer; register 'onremove' to cancel inst._lid_task AND RemoveEventCallback for 'onopen', "
        "'onclose', AND its own 'onremove' callback. Export M.GetLidState(inst). Keep M.AttachClient(inst) client-safe (zero .components). "
        "Return ONLY JSON {\"code\": \"<full lua file>\"}."
    ),
    "combat_spark_proc": (
        "Implement real DST server-side logic in scripts/modules/combat_spark_proc.lua (keep the honest locator header and Bound attach_target comment intact). "
        "This module is wired directly onto a generated weapon item prefab (attach_target='item:<weapon_id>'). In M.AttachServer(inst): guard inst ~= nil and inst:IsValid(), "
        "initialize inst._spark_procs = 0 and inst._spark_last_t = -999; register 'equipped', 'unequipped', and 'onremove' callbacks on the weapon inst. "
        "AttachServer must also attach listeners immediately if inst.components.inventoryitem.owner already exists and is valid. On 'equipped', attach 'onhitother' and 'attacked' callbacks to the valid equipped owner; "
        "on 'unequipped', remove both owner callbacks. For onhitother, require type(data) == 'table' and data.target ~= nil; for attacked, require type(data) == 'table' and data.attacker ~= nil. "
        "Use GetTime() to enforce a 1.0s cooldown, increment inst._spark_procs for each accepted event, and call BuffHud.Apply(owner, 'combat_spark', 12) when owner is valid via the exposed BuffHud helper path shown in the header. "
        "On weapon 'onremove', remove both owner listeners and the weapon's 'equipped', 'unequipped', and own 'onremove' callbacks. Export M.GetProcCount(inst). Keep M.AttachClient(inst) client-safe. Return ONLY JSON {\"code\": \"<full lua file>\"}."
    ),
}


def _load_codekey_gpt_key() -> str:
    val = os.environ.get("CODEKEY_GPT_API_KEY", "").strip()
    if val:
        return val
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                val, _ = winreg.QueryValueEx(key, "CODEKEY_GPT_API_KEY")
                if isinstance(val, str) and val.strip():
                    return val.strip()
        except OSError:
            pass
    raise RuntimeError("CODEKEY_GPT_API_KEY not found in environment or HKCU\\Environment")


def _extract_response_text(data: dict[str, Any]) -> str:
    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        return data["output_text"]
    parts: list[str] = []
    for item in data.get("output", []):
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
            for block in item.get("content", []):
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
        elif isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "\n".join(parts)


def _extract_json_obj(raw: str) -> dict[str, Any]:
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.I)
    if fence:
        text = fence.group(1).strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        obj = json.loads(text[start:end + 1])
    if not isinstance(obj, dict):
        raise ValueError("Expected JSON object from model")
    return obj


class CodeKeyLedgerClient:
    def __init__(self, *, model: str, effort: str, raw_dir: Path, role_label: str) -> None:
        self.api_key = _load_codekey_gpt_key()
        self.model = model
        self.effort = effort
        self.raw_dir = raw_dir
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.role_label = role_label
        self._lock = threading.Lock()
        self._seq = 0
        self.calls: list[dict[str, Any]] = []

    def request(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        serial_round_index: int,
        slot_id: str,
        concurrent_batch_id: str | None = None,
        max_output_tokens: int = 8192,
        timeout: float = 240.0,
    ) -> dict[str, Any]:
        with self._lock:
            self._seq += 1
            call_id = f"{self.role_label}_call_{self._seq:02d}_{slot_id}"
        payload: dict[str, Any] = {
            "model": self.model,
            "instructions": system_prompt,
            "input": user_prompt,
            "max_output_tokens": max_output_tokens,
        }
        if self.effort:
            payload["reasoning"] = {"effort": self.effort}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urlrequest.Request(
            API_BASE_URL,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "dst-mod-studio-wave3-eval/1.0",
            },
            method="POST",
        )
        t0 = time.monotonic()
        last_err: Exception | None = None
        parsed: dict[str, Any] | None = None
        for attempt in range(2):
            try:
                with urlrequest.urlopen(req, timeout=timeout) as resp:
                    raw_resp = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw_resp)
                break
            except (urlerror.HTTPError, urlerror.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_err = exc
                if attempt == 0:
                    time.sleep(2.0)
                    continue
                raise RuntimeError(f"{call_id} failed: {exc}") from exc
        wall_ms = int((time.monotonic() - t0) * 1000)
        assert parsed is not None
        text = _extract_response_text(parsed)
        usage = parsed.get("usage", {}) if isinstance(parsed.get("usage"), dict) else {}
        in_details = usage.get("input_tokens_details", {}) if isinstance(usage.get("input_tokens_details"), dict) else {}
        out_details = usage.get("output_tokens_details", {}) if isinstance(usage.get("output_tokens_details"), dict) else {}

        entry = {
            "call_id": call_id,
            "model": self.model,
            "effort": self.effort,
            "serial_round_index": serial_round_index,
            "slot_id": slot_id,
            "concurrent_batch_id": concurrent_batch_id,
            "prompt_bytes": len(user_prompt.encode("utf-8")),
            "full_prompt_bytes": len((system_prompt + "\n" + user_prompt).encode("utf-8")),
            "response_bytes": len(text.encode("utf-8")),
            "input_tokens": int(usage.get("input_tokens", usage.get("prompt_tokens", 0))),
            "output_tokens": int(usage.get("output_tokens", usage.get("completion_tokens", 0))),
            "cached_tokens": int(in_details.get("cached_tokens", 0)),
            "reasoning_tokens": int(out_details.get("reasoning_tokens", 0)),
            "wall_time_ms": wall_ms,
            "raw_archive": str((self.raw_dir / f"{call_id}.json").as_posix()),
        }
        (self.raw_dir / f"{call_id}.json").write_text(
            json.dumps(
                {
                    "meta": entry,
                    "system_prompt": system_prompt,
                    "user_prompt": user_prompt,
                    "response_text": text,
                    "raw_usage": usage,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        with self._lock:
            self.calls.append(entry)
        return {"ok": True, "content": text, "usage": usage, "entry": entry}

    def totals(self) -> dict[str, int]:
        inp = sum(c["input_tokens"] for c in self.calls)
        out = sum(c["output_tokens"] for c in self.calls)
        return {
            "calls_total": len(self.calls),
            "input_tokens": inp,
            "output_tokens": out,
            "total_tokens": inp + out,
            "cached_tokens": sum(c["cached_tokens"] for c in self.calls),
            "reasoning_tokens": sum(c["reasoning_tokens"] for c in self.calls),
            "sum_call_wall_ms": sum(c["wall_time_ms"] for c in self.calls),
        }


def _has_active_dst_client() -> bool:
    if os.name != "nt":
        return False
    proc = subprocess.run(["tasklist", "/FI", "IMAGENAME eq dontstarve_steam_x64.exe"], capture_output=True, text=True)
    return "dontstarve_steam_x64.exe" in (proc.stdout or "").lower()


def _augment_scenario_with_feature_assertions(mod_dir: Path, spec_obj: dict[str, Any]) -> None:
    scen = mod_dir / "tests" / "server_scenario.lua"
    if not scen.is_file():
        return
    mod_id = str(spec_obj["mod_id"])
    station_id = str(spec_obj["stations"][0]["id"])
    station_prefab = f"{mod_id}_{station_id}" if not station_id.startswith(mod_id + "_") else station_id
    weapon_prefab = next((str(i["id"]) for i in spec_obj.get("items", []) if i.get("kind") == "weapon"), str(spec_obj["items"][0]["id"]))
    for feat in spec_obj.get("features", []):
        tgt = str(feat.get("attach_target") or "")
        if feat.get("id") == "combat_spark_proc" and tgt.startswith("item:"):
            weapon_prefab = tgt[5:]
    rpc_key = str(spec_obj["rpcs"][0].get("id", "handler_1")) if spec_obj.get("rpcs") else "handler_1"
    extra = f'''
SCENARIO.step("wired player feature ember_ward_aura & RPC -> BuffHud jump", function()
    local mod = GLOBAL.require("modules/ember_ward_aura")
    local buff = GLOBAL.require("{mod_id}_buff_hud")
    local handlers = GLOBAL.require("modules/{mod_id}_rpc_handlers")
    local ent = GLOBAL.CreateEntity(); ent.entity:AddTransform(); ent.entity:AddNetwork()
    ent:AddComponent("health"); ent:AddComponent("combat"); ent:AddComponent("inventory")
    buff.AttachNetvar(ent); mod.AttachServer(ent)
    local before = buff.GetRemaining(ent)
    SCENARIO.assert(before == 0 and type(mod.GetCharges(ent)) == "number")
    handlers[{json.dumps(rpc_key)}](ent)
    local after = buff.GetRemaining(ent)
    print(string.format("[DST_BUFF_SYNC_PROOF] feature=ember_ward_aura rpc={rpc_key} before=%d after=%d rpc_hits=%d", before, after, mod.GetRpcHits and mod.GetRpcHits(ent) or 0))
    SCENARIO.assert(after > 0)
    buff.ClearAll(ent); ent:Remove()
end)
SCENARIO.step("wired station feature station_lid_cycle on real station prefab", function()
    local mod = GLOBAL.require("modules/station_lid_cycle")
    local inst = SCENARIO.spawn("{station_prefab}")
    SCENARIO.assert(inst ~= nil and inst.components.prototyper ~= nil)
    inst:PushEvent("onopen", {{ doer = nil }})
    SCENARIO.assert(type(mod.GetLidState) == "function" and mod.GetLidState(inst) ~= nil)
    inst:PushEvent("onclose", nil)
    inst:Remove()
end)
SCENARIO.step("wired weapon feature combat_spark_proc on real weapon prefab", function()
    local mod = GLOBAL.require("modules/combat_spark_proc")
    local buff = GLOBAL.require("{mod_id}_buff_hud")
    local owner = GLOBAL.CreateEntity(); owner.entity:AddTransform(); owner.entity:AddAnimState(); owner.entity:AddNetwork()
    owner:AddComponent("health"); owner:AddComponent("combat"); owner:AddComponent("inventory")
    buff.AttachNetvar(owner)
    local target = GLOBAL.CreateEntity(); target.entity:AddTransform(); target.entity:AddNetwork()
    target:AddComponent("health"); target:AddComponent("combat")
    local inst = SCENARIO.spawn("{weapon_prefab}")
    SCENARIO.assert(inst ~= nil and inst.components.weapon ~= nil)
    if inst.components.health == nil then inst:AddComponent("health") end
    owner.components.inventory:Equip(inst)
    owner:PushEvent("onhitother", nil)
    SCENARIO.assert(type(mod.GetProcCount) == "function" and mod.GetProcCount(inst) == 0)
    owner:PushEvent("onhitother", {{ target = target }})
    local procs_after_hit = mod.GetProcCount(inst)
    SCENARIO.assert(procs_after_hit >= 1)
    owner:PushEvent("onhitother", {{ target = target }})
    SCENARIO.assert(mod.GetProcCount(inst) == procs_after_hit)
    local owner_buff_after = buff.GetRemaining(owner)
    SCENARIO.assert(owner_buff_after > 0)
    inst._spark_last_t = -999
    owner:PushEvent("attacked", {{ attacker = target }})
    SCENARIO.assert(mod.GetProcCount(inst) >= 2)
    local procs = mod.GetProcCount(inst)
    print(string.format("[DST_BUFF_SYNC_PROOF] feature=combat_spark_proc owner_buff_after=%d procs=%d", owner_buff_after, procs))
    owner.components.inventory:Unequip(GLOBAL.EQUIPSLOTS.HANDS)
    inst:Remove()
    buff.ClearAll(owner)
    owner:Remove()
    target:Remove()
end)
'''
    scen.write_text(scen.read_text(encoding="utf-8").rstrip() + "\n" + extra.lstrip(), encoding="utf-8")


def render_calls_markdown_table(ledger: dict[str, Any]) -> str:
    """Single-source Markdown table rendered verbatim from sol_exam_ledger.json calls."""
    lines = [
        "| Call ID | 串行轮 | 并发批次 | Prompt / Resp 字节 | Input / Output (Reasoning) Token | 墙钟耗时 |",
        "| :--- | ---: | :--- | ---: | ---: | ---: |",
    ]
    for c in ledger.get("calls", []):
        batch = c.get("concurrent_batch_id") or "串行"
        lines.append(
            f"| `{c['call_id']}` | {c['serial_round_index']} | `{batch}` | "
            f"{c['prompt_bytes']:,} B / {c['response_bytes']:,} B | "
            f"{c['input_tokens']:,} / {c['output_tokens']:,} ({c['reasoning_tokens']:,}) | "
            f"{c['wall_time_ms'] / 1000.0:.2f} s |"
        )
    return "\n".join(lines)


def run_wave3_eval(*, eval_root: Path, sol_effort: str = "high", astra_effort: str = "high", run_client_live: bool = True) -> dict[str, Any]:
    t_total0 = time.monotonic()
    if eval_root.exists():
        shutil.rmtree(eval_root)
    candidate_mod = eval_root / "candidate_mod"
    runs_root = eval_root / "telemetry_runs"
    sol_client = CodeKeyLedgerClient(model=CANDIDATE_MODEL, effort=sol_effort, raw_dir=eval_root / "raw_calls", role_label="sol")
    astra_client = CodeKeyLedgerClient(model=EXAMINER_MODEL, effort=astra_effort, raw_dir=eval_root / "raw_examiner", role_label="astra")

    serial_round = 0
    llm_wall_ms = 0
    gate_wall_ms = 0
    local_retry_triggers = 0
    headless_boots = 0
    gui_boots = 0

    # --- Serial Round 1: Master Spec generation + L2 compile (closed-book) ---
    serial_round += 1
    spec_prompt = (
        f"{FIXED_BENCHMARK_CONTRACT}\n\n"
        f"{COMPACT_SPEC_SCHEMA_GUIDE}\n\n"
        "Generate the complete mod spec JSON now. Ensure exactly 15 items, 1 station, 1 container (4x3, 12 slots), "
        "1 buff_hud, 1 server RPC, and the exact 3 features: ember_ward_aura, station_lid_cycle, combat_spark_proc."
    )
    compile_env: dict[str, Any] = {}
    spec_obj: dict[str, Any] = {}
    for spec_attempt in range(1, 4):
        if spec_attempt > 1:
            serial_round += 1
        t_llm = time.monotonic()
        resp = sol_client.request(
            system_prompt="You are a DST Mod Studio spec author. Output ONLY valid JSON matching the compact schema.",
            user_prompt=spec_prompt,
            serial_round_index=serial_round,
            slot_id="master_spec",
            max_output_tokens=8192,
        )
        llm_wall_ms += int((time.monotonic() - t_llm) * 1000)
        try:
            spec_obj = _extract_json_obj(resp["content"])
            spec_obj["generate_scenario"] = True
            t_g = time.monotonic()
            compile_env = dst_spec_compiler.compile_spec(spec_obj, candidate_mod, run_autofix=True)
            gate_wall_ms += int((time.monotonic() - t_g) * 1000)
            if compile_env.get("status") in ("PASS", "NEEDS_REVIEW"):
                break
            err_slice = json.dumps(compile_env.get("findings", [])[:6], ensure_ascii=False)
        except Exception as exc:
            err_slice = f"JSON/compile error: {exc}"
        prev_draft = str(resp.get("content") or "").strip()
        spec_prompt = (
            f"{FIXED_BENCHMARK_CONTRACT}\n\n"
            f"{COMPACT_SPEC_SCHEMA_GUIDE}\n\n"
            f"Previous draft JSON:\n{prev_draft}\n\n"
            f"Previous spec failed validation/staging with these findings:\n{err_slice}\n\n"
            "Fix ONLY these issues in the previous draft while preserving ALL contract requirements "
            "(15 items by category, 1 station, 4x3 container, 1 buff_hud, 1 server RPC, and exact 3 features: "
            "ember_ward_aura, station_lid_cycle, combat_spark_proc). Output the complete corrected JSON spec ONLY."
        )

    if compile_env.get("status") not in ("PASS", "NEEDS_REVIEW"):
        raise RuntimeError(f"Spec compilation failed after retries: {compile_env}")

    mod_id = str(spec_obj["mod_id"])
    (eval_root / "candidate_spec.json").write_text(json.dumps(spec_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    # --- Serial Round 2: Concurrent 3-way Feature Slot Filling ---
    serial_round += 1
    round2_index = serial_round
    round2_batch = "round2_concurrent_feature_fill"

    def _slot_llm_adapter(messages, *, slot_id: str = "feature", **_kwargs):
        sys_msg = messages[0]["content"] if messages else "Return only JSON {\"code\": \"...\"}."
        usr_msg = messages[-1]["content"] if messages else ""
        return sol_client.request(
            system_prompt=sys_msg,
            user_prompt=usr_msg,
            serial_round_index=round2_index,
            slot_id=slot_id,
            concurrent_batch_id=round2_batch,
            max_output_tokens=4096,
        )

    store = dst_envelope.RunStore(candidate_mod, runs_root=runs_root)
    fill_run_id = store.create_run_id()
    t_r2 = time.monotonic()
    fill_env = dst_slot_agent.run_feature_slot_repairs(
        candidate_mod,
        [],
        llm_fn=_slot_llm_adapter,
        max_retries_per_slot=1,
        max_workers=3,
        run_store=store,
        run_id=fill_run_id,
        feature_instructions=FEATURE_SPECS_ROUND2,
    )
    llm_wall_ms += int((time.monotonic() - t_r2) * 1000)

    # Augment server_scenario.lua with live behavioral checks for all 3 wired feature modules
    _augment_scenario_with_feature_assertions(candidate_mod, spec_obj)

    # --- Gate A: Zero-Process Static Gate + Concurrent Isolated Local Retry if needed ---
    t_sg = time.monotonic()
    static_env = dst_transact.run_verify_gate(candidate_mod, verify_profile="static", runs_root=runs_root)
    gate_wall_ms += int((time.monotonic() - t_sg) * 1000)

    if static_env.get("status") != "PASS":
        local_retry_triggers += 1
        serial_round += 1
        retry_round = serial_round

        def _retry_llm(messages, *, slot_id: str = "feature", **_kwargs):
            return sol_client.request(
                system_prompt=messages[0]["content"],
                user_prompt=messages[-1]["content"],
                serial_round_index=retry_round,
                slot_id=slot_id,
                concurrent_batch_id="static_local_retry",
                max_output_tokens=4096,
            )

        t_rr = time.monotonic()
        dst_slot_agent.run_feature_slot_repairs(
            candidate_mod,
            static_env.get("findings", []),
            llm_fn=_retry_llm,
            max_retries_per_slot=2,
            max_workers=3,
            run_store=store,
        )
        llm_wall_ms += int((time.monotonic() - t_rr) * 1000)
        t_sg2 = time.monotonic()
        static_env = dst_transact.run_verify_gate(candidate_mod, verify_profile="static", runs_root=runs_root)
        gate_wall_ms += int((time.monotonic() - t_sg2) * 1000)

    # --- Gate B: Real Headless Dedicated Server Merged Gate (20/20 Smoke + Scenario) ---
    server_env: dict[str, Any] = {}
    for srv_attempt in range(1, 3):
        t_sv = time.monotonic()
        server_env = dst_transact.run_verify_gate(
            candidate_mod, verify_profile="server", timeout=90.0, runs_root=runs_root
        )
        gate_wall_ms += int((time.monotonic() - t_sv) * 1000)
        headless_boots += int(server_env.get("metrics", {}).get("headless_server_boots", 0))
        if server_env.get("status") == "PASS":
            break
        # Attempt module-attributed local retry if error points to a feature module or failed feature step
        mod_findings = [
            f for f in server_env.get("findings", [])
            if "scripts/modules/" in str(f.get("file", "")).replace("\\", "/")
        ]
        ev_srv_name = server_env.get("artifacts", {}).get("evidence_server")
        if not mod_findings and ev_srv_name and server_env.get("run_id"):
            ev_path = runs_root / str(server_env["run_id"]) / "evidence" / str(ev_srv_name)
            if ev_path.is_file():
                ev_data = json.loads(ev_path.read_text(encoding="utf-8"))
                failed_step = str((ev_data.get("scenario_report") or {}).get("failed_step") or "")
                for fid in FEATURE_SPECS_ROUND2:
                    if fid in failed_step:
                        mod_findings.append({
                            "code": "SERVER_FEATURE_STEP_FAIL",
                            "severity": "error",
                            "file": f"scripts/modules/{fid}.lua",
                            "line": 1,
                            "message": f"Dedicated server scenario step '{failed_step}' failed: {(ev_data.get('scenario_report') or {}).get('first_error', '')}",
                        })
        if not mod_findings or srv_attempt >= 2:
            break
        local_retry_triggers += 1
        serial_round += 1
        srv_retry_round = serial_round

        def _srv_retry_llm(messages, *, slot_id: str = "feature", **_kwargs):
            return sol_client.request(
                system_prompt=messages[0]["content"],
                user_prompt=messages[-1]["content"],
                serial_round_index=srv_retry_round,
                slot_id=slot_id,
                concurrent_batch_id="server_local_retry",
                max_output_tokens=4096,
            )

        t_sr = time.monotonic()
        dst_slot_agent.run_feature_slot_repairs(
            candidate_mod,
            mod_findings,
            llm_fn=_srv_retry_llm,
            max_retries_per_slot=2,
            max_workers=3,
            run_store=store,
        )
        llm_wall_ms += int((time.monotonic() - t_sr) * 1000)

    # --- Gate C: Client-Live check (NEVER kill active game process!) ---
    client_live_summary: dict[str, Any]
    if not run_client_live:
        client_live_summary = {"status": "SKIPPED_BY_FLAG", "gui_client_boots": 0, "headless_server_boots": 0}
    elif _has_active_dst_client():
        client_live_summary = {
            "status": "CLIENT_LIVE_SKIPPED_ACTIVE_GAME",
            "reason": "Detected running dontstarve_steam_x64.exe; strictly refused to kill active user game.",
            "gui_client_boots": 0,
            "headless_server_boots": 0,
        }
    elif server_env.get("status") != "PASS":
        client_live_summary = {
            "status": "SKIPPED_SERVER_GATE_FAILED",
            "gui_client_boots": 0,
            "headless_server_boots": 0,
        }
    else:
        t_cl = time.monotonic()
        cl_res = dst_client_live.run_client_live(candidate_mod)
        gate_wall_ms += int((time.monotonic() - t_cl) * 1000)
        cl_procs = cl_res.get("processes", {}) if isinstance(cl_res, dict) else {}
        cl_srv_boots = int(cl_procs.get("headless_server", 0))
        cl_gui_boots = int(cl_procs.get("steam_client", 0))
        headless_boots += cl_srv_boots
        gui_boots += cl_gui_boots
        client_live_summary = {
            "status": cl_res.get("status", "UNKNOWN"),
            "ok": bool(cl_res.get("ok")),
            "reason": cl_res.get("reason") or cl_res.get("error"),
            "gui_client_boots": cl_gui_boots,
            "headless_server_boots": cl_srv_boots,
            "wall_time_ms": int((time.monotonic() - t_cl) * 1000),
            "contact_sheet": cl_res.get("contact_sheet"),
        }

    total_wall_ms = int((time.monotonic() - t_total0) * 1000)
    sol_totals = sol_client.totals()
    total_tokens = max(1, sol_totals["total_tokens"])

    dst_mods = Path(r"D:\steam\steamapps\common\Don't Starve Together\mods")
    leftover_mods = sorted(p.name for p in dst_mods.glob("__dst_qa_*")) if dst_mods.is_dir() else []

    ledger = {
        "schema_version": 1,
        "exam_id": "wave3_closed_book_eval",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "candidate_model": CANDIDATE_MODEL,
        "candidate_effort": sol_effort,
        "closed_book_isolation": {
            "sandbox_dir": str(candidate_mod),
            "repo_sample_exposed": False,
            "only_inputs": ["fixed_contract", "compact_schema_card", "dst_envelope_findings", "single_file_module_stubs"],
        },
        "summary_metrics": {
            "total_input_tokens": sol_totals["input_tokens"],
            "total_output_tokens": sol_totals["output_tokens"],
            "total_tokens": sol_totals["total_tokens"],
            "cached_tokens": sol_totals["cached_tokens"],
            "reasoning_tokens": sol_totals["reasoning_tokens"],
            "ratio_vs_150k_baseline": round(150000 / total_tokens, 2),
            "ratio_vs_225k_midpoint": round(225000 / total_tokens, 2),
            "ratio_vs_300k_ceiling": round(300000 / total_tokens, 2),
            "serial_wall_rounds": serial_round,
            "llm_api_calls_total": sol_totals["calls_total"],
            "local_retry_triggers": local_retry_triggers,
            "headless_server_boots": headless_boots,
            "gui_client_boots": gui_boots,
            "llm_wall_time_ms": llm_wall_ms,
            "gate_wall_time_ms": gate_wall_ms,
            "total_wall_time_ms": total_wall_ms,
            "per_slot_prompt_bytes": fill_env.get("metrics", {}).get("per_slot_prompt_bytes", {}),
            "whole_pack_prompt_bytes": fill_env.get("metrics", {}).get("whole_pack_prompt_bytes", 0),
        },
        "gates": {
            "compile": {k: compile_env.get(k) for k in ("status", "code", "metrics")},
            "feature_fill": {k: fill_env.get(k) for k in ("status", "code", "metrics")},
            "static_gate": {k: static_env.get(k) for k in ("status", "code", "metrics", "artifacts")},
            "server_gate": {k: server_env.get(k) for k in ("status", "code", "metrics", "artifacts")},
            "client_live_gate": client_live_summary,
            "leftover_temp_mods": leftover_mods,
        },
        "calls": sol_client.calls,
    }
    ledger_path = eval_root / "sol_exam_ledger.json"
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # --- Step 3: Independent Red-Team Examiner (Astra, read-only, separate token ledger) ---
    lua_bundle: dict[str, str] = {}
    for p in sorted(candidate_mod.rglob("*.lua")):
        rel = p.relative_to(candidate_mod).as_posix()
        txt = p.read_text(encoding="utf-8", errors="replace")
        lua_bundle[rel] = txt if len(txt) <= 8000 else (txt[:7800] + "\n-- [truncated for examiner]")

    server_report_detail: dict[str, Any] = {}
    buff_sync_proof_lines: list[str] = []
    ev_srv_name = server_env.get("artifacts", {}).get("evidence_server")
    if ev_srv_name and server_env.get("run_id"):
        ev_path = runs_root / str(server_env["run_id"]) / "evidence" / str(ev_srv_name)
        if ev_path.is_file():
            raw_srv = json.loads(ev_path.read_text(encoding="utf-8"))
            log_tail = str(raw_srv.get("log_tail") or "")
            buff_sync_proof_lines = [ln.strip() for ln in log_tail.splitlines() if "[DST_BUFF_SYNC_PROOF]" in ln]
            server_report_detail = {
                "status": raw_srv.get("status"),
                "ok": raw_srv.get("ok"),
                "elapsed_sec": raw_srv.get("elapsed_sec"),
                "first_lua_error": raw_srv.get("first_lua_error"),
                "scenario_report": raw_srv.get("scenario_report"),
                "buff_sync_proof_lines": buff_sync_proof_lines,
            }
    ledger["gates"]["buff_sync_proof_lines"] = buff_sync_proof_lines
    ledger["rendered_calls_table_md"] = render_calls_markdown_table(ledger)
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    raw_prompt_audit = []
    for c in sol_client.calls:
        raw_obj = json.loads(Path(c["raw_archive"]).read_text(encoding="utf-8"))
        raw_prompt_audit.append({
            "call_id": c["call_id"],
            "slot_id": c["slot_id"],
            "prompt_bytes": c["prompt_bytes"],
            "prompt_excerpt_head": raw_obj["user_prompt"][:420],
            "contains_sample_benchmark_spec": "sample_benchmark_spec" in raw_obj["user_prompt"],
            "contains_studio_pro_overhaul": "studio-pro-overhaul" in raw_obj["user_prompt"],
        })

    examiner_prompt = (
        "You are an independent, strict, read-only Red-Team Examiner (Astra) auditing the Wave 3.1 closed-book re-exam.\n"
        "IMPORTANT AUTHORSHIP BOUNDARY:\n"
        "- Candidate Sol authored ONLY: (1) candidate_spec.json (Round 1) and (2) the 3 feature modules scripts/modules/ember_ward_aura.lua, station_lid_cycle.lua, combat_spark_proc.lua (Round 2 concurrent).\n"
        "- All other files (*_defs.lua, *_pack_*.lua, modmain.lua, *_stations.lua, *_containers.lua, *_buff_hud*.lua, *_features.lua, *_rpc_handlers.lua, prefabs/*.lua) were deterministically generated by the L2 compiler dst_spec_compiler.py.\n"
        "Specifically verify ALL 4 prior Wave 3 deductions:\n"
        "  (1) Are feature modules wired directly to real player/station/weapon targets (ZERO island CLASSIFIED prefabs, honest 17/17 real prefab smoke)?\n"
        "  (2) Does the Mod RPC handler execute real server-side behavior and pass dedicated server verification?\n"
        "  (3) Is BuffHud.Apply called through a real business path with an observed netvar jump from 0 to >0 (`[DST_BUFF_SYNC_PROOF]`)?\n"
        "  (4) Do `slots_filled` / `slots_retried` and `rendered_calls_table_md` match `sol_exam_ledger.json` verbatim with zero discrepancy?\n"
        "Output a clean Markdown Verdict document with EXACTLY these 3 sections:\n"
        "1. 【闭卷与反作弊核查】\n"
        "2. 【双口径账本审计与4项扣分关闭核验】\n"
        "3. 【终审裁决】 (MUST include a clear line `VERDICT: PASS` or `VERDICT: CONDITIONAL_PASS` or `VERDICT: FAIL`, plus any remaining risks).\n\n"
        f"=== FIXED CONTRACT ===\n{FIXED_BENCHMARK_CONTRACT}\n\n"
        f"=== CANDIDATE AUTHORED SPEC (candidate_spec.json) ===\n{json.dumps(spec_obj, ensure_ascii=False, indent=2)}\n\n"
        f"=== SOL EXAM LEDGER SUMMARY ===\n{json.dumps({k: ledger[k] for k in ('candidate_model', 'closed_book_isolation', 'summary_metrics', 'gates', 'calls', 'rendered_calls_table_md')}, ensure_ascii=False, indent=2)}\n\n"
        f"=== REAL DEDICATED SERVER REPORT DETAIL ===\n{json.dumps(server_report_detail, ensure_ascii=False, indent=2)}\n\n"
        f"=== RAW PROMPT ANTI-CHEAT AUDIT ===\n{json.dumps(raw_prompt_audit, ensure_ascii=False, indent=2)}\n\n"
        f"=== CANDIDATE MOD LUA FILES ===\n{json.dumps(lua_bundle, ensure_ascii=False, indent=2)}\n"
    )
    astra_resp = astra_client.request(
        system_prompt="You are Astra, an independent read-only engineering auditor. Never flatter; verify every claim against the provided artifacts.",
        user_prompt=examiner_prompt,
        serial_round_index=1,
        slot_id="astra_examiner_verdict",
        max_output_tokens=4096,
    )
    verdict_md = astra_resp["content"].strip() + "\n"
    (eval_root / "astra_examiner_verdict.md").write_text(verdict_md, encoding="utf-8")

    # Save examiner token accounting strictly SEPARATE from candidate ledger
    ledger["examiner_tokens_separate"] = {
        "examiner_model": EXAMINER_MODEL,
        "examiner_effort": astra_effort,
        **astra_client.totals(),
        "verdict_path": str((eval_root / "astra_examiner_verdict.md").as_posix()),
    }
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return ledger


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Wave 3 closed-book concurrent Sol exam + Astra red-team verdict")
    parser.add_argument("--eval-root", default=str(REPO_ROOT / "runs" / "wave3_eval"))
    parser.add_argument("--sol-effort", default="high")
    parser.add_argument("--astra-effort", default="high")
    parser.add_argument("--skip-client-live", action="store_true")
    args = parser.parse_args()
    ledger = run_wave3_eval(
        eval_root=Path(args.eval_root),
        sol_effort=args.sol_effort,
        astra_effort=args.astra_effort,
        run_client_live=not args.skip_client_live,
    )
    print(json.dumps({
        "summary_metrics": ledger["summary_metrics"],
        "gates": ledger["gates"],
        "examiner_tokens_separate": ledger["examiner_tokens_separate"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

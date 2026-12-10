#!/usr/bin/env python3
"""Cross-platform DST source API snapshot and cross-version diff engine.

Standard library only; never modifies game files. Supports:
- ``capture --out <json>``: extract API surface from ``scripts.zip`` into JSON.
- ``diff <old.json> <new.json> [--mod-dir <dir>]``: report added/removed/changed
  APIs and optionally cross-scan a Mod directory for impacted Lua call sites.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

_IMPORT_ERROR: ImportError | None = None
try:
    from dst_graph import (  # noqa: E402
        ExtractedFacts,
        _infer_build_from_zip,
        compute_file_sha256,
        extract_lua_facts,
        strip_lua_comments,
    )
    from dst_locator import locate_scripts_zip  # noqa: E402
except ImportError as exc:
    _IMPORT_ERROR = exc

SNAPSHOT_SCHEMA_VERSION = "1"


def capture_snapshot(
    out_path: str | os.PathLike[str] | None = None,
    zip_path: str | os.PathLike[str] | None = None,
    game_home: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Capture a deterministic JSON-serializable API snapshot from ``scripts.zip``."""
    resolved_zip = locate_scripts_zip(zip_path=zip_path, game_home=game_home)
    if resolved_zip is None:
        raise FileNotFoundError("Could not locate DST scripts.zip. Provide --zip or --game-home or set DST_GAME_HOME.")

    scripts_sha256 = compute_file_sha256(resolved_zip)
    build_id = _infer_build_from_zip(resolved_zip, game_home)
    facts = ExtractedFacts()
    files_map: dict[str, str] = {}

    with zipfile.ZipFile(resolved_zip, "r") as zf:
        lua_infos = sorted(
            (info for info in zf.infolist() if not info.is_dir() and info.filename.endswith(".lua")),
            key=lambda i: i.filename,
        )
        for info in lua_infos:
            raw_bytes = zf.read(info.filename)
            raw_text = raw_bytes.decode("utf-8", errors="replace")
            norm_path = info.filename.replace("\\", "/")
            files_map[norm_path] = hashlib.sha256(raw_bytes).hexdigest()
            extract_lua_facts(norm_path, raw_text, facts)

    components: dict[str, dict[str, Any]] = {}
    for comp, _cls, member, kind, params, fpath, line in facts.components:
        entry = components.setdefault(comp, {"file": fpath, "methods": {}, "fields": []})
        if kind == "method":
            entry["methods"][member] = {"params": params or "", "line": line}
        elif member not in entry["fields"]:
            entry["fields"].append(member)

    replicas: dict[str, dict[str, Any]] = {}
    for comp, _cls, member, kind, params, nv_type, nv_name, evt, source, fpath, line in facts.replicas:
        entry = replicas.setdefault(comp, {"file": fpath, "methods": {}, "netvars": {}})
        if kind == "method":
            entry["methods"][member] = {"params": params or "", "line": line}
        elif kind == "netvar":
            resolved_type = nv_type
            resolved_evt = evt
            if resolved_type is None and nv_name in facts.classified_netvars:
                c_type, c_evt = facts.classified_netvars[nv_name]
                resolved_type = c_type
                resolved_evt = resolved_evt or c_evt
            key = nv_name or member
            entry["netvars"][key] = {
                "type": resolved_type,
                "event": resolved_evt,
                "source": source,
                "line": line,
            }

    prefabs: dict[str, dict[str, Any]] = {}
    for pname, kind, fpath, line, _deps in facts.prefabs:
        prefabs.setdefault(pname, {"kind": kind, "file": fpath, "line": line})

    event_buckets: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"push_count": 0, "listen_count": 0, "push_files": set(), "listen_files": set()}
    )
    for evt_name, direction, _via, _target, fpath, _line in facts.events:
        b = event_buckets[evt_name]
        if direction == "push":
            b["push_count"] += 1
            b["push_files"].add(fpath)
        else:
            b["listen_count"] += 1
            b["listen_files"].add(fpath)
    events = {
        k: {
            "push_count": v["push_count"],
            "listen_count": v["listen_count"],
            "push_files": sorted(v["push_files"]),
            "listen_files": sorted(v["listen_files"]),
        }
        for k, v in sorted(event_buckets.items())
    }

    actions: dict[str, dict[str, Any]] = {}
    for aname, prio, dist, mnt, _opts, fpath, line in facts.actions:
        actions[aname] = {
            "priority": prio,
            "distance": dist,
            "mount_valid": mnt,
            "file": fpath,
            "line": line,
        }

    rpcs: dict[str, dict[str, Any]] = {}
    for ns, rname, direction, params, fpath, line in facts.rpcs:
        rpcs[f"{ns}.{rname}"] = {
            "namespace": ns,
            "name": rname,
            "direction": direction,
            "params": params or "",
            "file": fpath,
            "line": line,
        }

    snapshot: dict[str, Any] = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "build": build_id,
        "scripts_sha256": scripts_sha256,
        "counts": {
            "files": len(files_map),
            "components": len(components),
            "replicas": len(replicas),
            "prefabs": len(prefabs),
            "events": len(events),
            "actions": len(actions),
            "rpcs": len(rpcs),
        },
        "files": files_map,
        "components": dict(sorted(components.items())),
        "replicas": dict(sorted(replicas.items())),
        "prefabs": dict(sorted(prefabs.items())),
        "events": events,
        "actions": dict(sorted(actions.items())),
        "rpcs": dict(sorted(rpcs.items())),
    }

    if out_path is not None:
        dest = Path(out_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

    return snapshot


def _diff_component_like(
    old_map: dict[str, Any],
    new_map: dict[str, Any],
) -> tuple[list[str], list[str], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    old_names = set(old_map)
    new_names = set(new_map)
    added_entities = sorted(new_names - old_names)
    removed_entities = sorted(old_names - new_names)

    methods_added: list[dict[str, Any]] = []
    methods_removed: list[dict[str, Any]] = []
    methods_changed: list[dict[str, Any]] = []

    for comp in sorted(old_names & new_names):
        old_methods = old_map[comp].get("methods", {})
        new_methods = new_map[comp].get("methods", {})
        old_mset = set(old_methods)
        new_mset = set(new_methods)
        for m in sorted(new_mset - old_mset):
            methods_added.append(
                {
                    "component": comp,
                    "method": m,
                    "params": new_methods[m].get("params", ""),
                    "file": new_map[comp].get("file"),
                    "line": new_methods[m].get("line"),
                }
            )
        for m in sorted(old_mset - new_mset):
            methods_removed.append(
                {
                    "component": comp,
                    "method": m,
                    "params": old_methods[m].get("params", ""),
                    "file": old_map[comp].get("file"),
                    "line": old_methods[m].get("line"),
                }
            )
        for m in sorted(old_mset & new_mset):
            old_p = old_methods[m].get("params", "")
            new_p = new_methods[m].get("params", "")
            if old_p != new_p:
                methods_changed.append(
                    {
                        "component": comp,
                        "method": m,
                        "old_params": old_p,
                        "new_params": new_p,
                        "file": new_map[comp].get("file"),
                        "line": new_methods[m].get("line"),
                    }
                )

    return added_entities, removed_entities, methods_added, methods_removed, methods_changed


def _scan_mod_impacts(mod_dir: Path, diff_data: dict[str, Any]) -> list[dict[str, Any]]:
    if not mod_dir.is_dir():
        raise FileNotFoundError(f"Mod directory not found: {mod_dir}")

    impacts: list[dict[str, Any]] = []
    lua_files = sorted(p for p in mod_dir.rglob("*.lua") if p.is_file())
    if not lua_files:
        return impacts

    removed_comps = set(diff_data["components"]["removed"])
    removed_comp_methods = {(x["component"], x["method"]): x for x in diff_data["components"]["methods_removed"]}
    changed_comp_methods = {(x["component"], x["method"]): x for x in diff_data["components"]["methods_changed"]}

    removed_replicas = set(diff_data["replicas"]["removed"])
    removed_rep_methods = {(x["component"], x["method"]): x for x in diff_data["replicas"]["methods_removed"]}
    changed_rep_methods = {(x["component"], x["method"]): x for x in diff_data["replicas"]["methods_changed"]}
    removed_netvars = {(x["component"], x["netvar"]): x for x in diff_data["replicas"]["netvars_removed"]}
    changed_netvars = {(x["component"], x["netvar"]): x for x in diff_data["replicas"]["netvars_changed"]}

    removed_prefabs = set(diff_data["prefabs"]["removed"])
    removed_events = set(diff_data["events"]["removed"])
    removed_actions = set(diff_data["actions"]["removed"])
    changed_actions = {x["action"]: x for x in diff_data["actions"]["changed"]}
    removed_rpcs = set(diff_data["rpcs"]["removed"])
    changed_rpcs = {x["rpc"]: x for x in diff_data["rpcs"]["changed"]}

    # Precompile broad matchers to avoid scanning unaffected files repeatedly
    comp_postinit_re = re.compile(r"""AddComponentPostInit\s*\(\s*(["'])([A-Za-z0-9_]+)\1""")
    comp_access_re = re.compile(r"\bcomponents\.([A-Za-z0-9_]+)(?:\s*[:.]\s*([A-Za-z_]\w*))?")
    rep_access_re = re.compile(r"\breplica\.([A-Za-z0-9_]+)(?:\s*[:.]\s*([A-Za-z_]\w*))?")
    method_call_re = re.compile(r":([A-Za-z_]\w*)\s*\(")
    classified_re = re.compile(r"\bclassified\.([A-Za-z_]\w*)")
    prefab_re = re.compile(r"""\b(?:AddPrefabPostInit|SpawnPrefab)\s*\(\s*(["'])([^"']+)\1""")
    event_re = re.compile(
        r"""\b(?:ListenForEvent|PushEvent|RemoveEventCallback|EventHandler)\s*\(\s*(["'])([^"']+)\1"""
    )
    action_re = re.compile(r"\bACTIONS\.([A-Z0-9_]+)\b")
    rpc_re = re.compile(r"\b(RPC|CLIENT_RPC|SHARD_RPC)\.([A-Za-z_]\w*)\b")

    for lua_file in lua_files:
        try:
            raw = lua_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        clean = strip_lua_comments(raw)
        rel_path = str(lua_file.relative_to(mod_dir)).replace("\\", "/")
        lines = clean.splitlines()

        # Track components/replicas referenced anywhere in the file for indirect `c:Method()` detection
        file_comps = {m.group(1) for m in comp_access_re.finditer(clean)} | {
            m.group(2) for m in comp_postinit_re.finditer(clean)
        }
        file_reps = {m.group(1) for m in rep_access_re.finditer(clean)}

        for line_no, line_text in enumerate(lines, 1):
            snippet = line_text.strip()[:200]
            if not snippet:
                continue

            for m in comp_postinit_re.finditer(line_text):
                comp = m.group(2)
                if comp in removed_comps:
                    impacts.append(
                        {
                            "category": "component",
                            "api": comp,
                            "change_type": "removed",
                            "severity": "breaking",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Component '{comp}' removed in new build.",
                        }
                    )

            seen_direct: set[tuple[str, str, int]] = set()
            for m in comp_access_re.finditer(line_text):
                comp, meth = m.group(1), m.group(2)
                if comp in removed_comps:
                    impacts.append(
                        {
                            "category": "component",
                            "api": comp,
                            "change_type": "removed",
                            "severity": "breaking",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Component '{comp}' removed in new build.",
                        }
                    )
                if meth and (comp, meth) in removed_comp_methods:
                    seen_direct.add((comp, meth, line_no))
                    impacts.append(
                        {
                            "category": "component_method",
                            "api": f"{comp}:{meth}",
                            "change_type": "removed",
                            "severity": "breaking",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Method '{comp}:{meth}' removed in new build.",
                        }
                    )
                elif meth and (comp, meth) in changed_comp_methods:
                    seen_direct.add((comp, meth, line_no))
                    ch = changed_comp_methods[(comp, meth)]
                    impacts.append(
                        {
                            "category": "component_method",
                            "api": f"{comp}:{meth}",
                            "change_type": "signature_changed",
                            "severity": "warning",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Params changed: ({ch['old_params']}) -> ({ch['new_params']})",
                        }
                    )

            for m in rep_access_re.finditer(line_text):
                comp, meth = m.group(1), m.group(2)
                if comp in removed_replicas:
                    impacts.append(
                        {
                            "category": "replica",
                            "api": f"{comp}_replica",
                            "change_type": "removed",
                            "severity": "breaking",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Replica '{comp}_replica' removed in new build.",
                        }
                    )
                if meth and (comp, meth) in removed_rep_methods:
                    seen_direct.add((f"{comp}_replica", meth, line_no))
                    impacts.append(
                        {
                            "category": "replica_method",
                            "api": f"{comp}_replica:{meth}",
                            "change_type": "removed",
                            "severity": "breaking",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Replica method '{comp}_replica:{meth}' removed in new build.",
                        }
                    )
                elif meth and (comp, meth) in changed_rep_methods:
                    seen_direct.add((f"{comp}_replica", meth, line_no))
                    ch = changed_rep_methods[(comp, meth)]
                    impacts.append(
                        {
                            "category": "replica_method",
                            "api": f"{comp}_replica:{meth}",
                            "change_type": "signature_changed",
                            "severity": "warning",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Params changed: ({ch['old_params']}) -> ({ch['new_params']})",
                        }
                    )

            # Indirect calls like `local comp = inst.components.health; comp:OldMethod()`
            for m in method_call_re.finditer(line_text):
                meth = m.group(1)
                for comp in file_comps:
                    if (comp, meth, line_no) in seen_direct:
                        continue
                    if (comp, meth) in removed_comp_methods:
                        impacts.append(
                            {
                                "category": "component_method",
                                "api": f"{comp}:{meth}",
                                "change_type": "removed",
                                "severity": "breaking",
                                "file": rel_path,
                                "line": line_no,
                                "snippet": snippet,
                                "detail": f"Method '{comp}:{meth}' removed (file references '{comp}').",
                            }
                        )
                    elif (comp, meth) in changed_comp_methods:
                        ch = changed_comp_methods[(comp, meth)]
                        impacts.append(
                            {
                                "category": "component_method",
                                "api": f"{comp}:{meth}",
                                "change_type": "signature_changed",
                                "severity": "warning",
                                "file": rel_path,
                                "line": line_no,
                                "snippet": snippet,
                                "detail": f"Params changed: ({ch['old_params']}) -> ({ch['new_params']})",
                            }
                        )
                for comp in file_reps:
                    if (f"{comp}_replica", meth, line_no) in seen_direct:
                        continue
                    if (comp, meth) in removed_rep_methods:
                        impacts.append(
                            {
                                "category": "replica_method",
                                "api": f"{comp}_replica:{meth}",
                                "change_type": "removed",
                                "severity": "breaking",
                                "file": rel_path,
                                "line": line_no,
                                "snippet": snippet,
                                "detail": f"Replica method '{comp}_replica:{meth}' removed (file references replica).",
                            }
                        )

            for m in classified_re.finditer(line_text):
                nv = m.group(1)
                for (comp, rnv), info in removed_netvars.items():
                    if rnv == nv and (comp in file_reps or comp in file_comps or "classified" in line_text):
                        impacts.append(
                            {
                                "category": "replica_netvar",
                                "api": f"{comp}_replica.{nv}",
                                "change_type": "removed",
                                "severity": "breaking",
                                "file": rel_path,
                                "line": line_no,
                                "snippet": snippet,
                                "detail": f"Replica netvar '{nv}' ({info.get('type')}) removed.",
                            }
                        )
                for (comp, rnv), info in changed_netvars.items():
                    if rnv == nv and (comp in file_reps or comp in file_comps or "classified" in line_text):
                        impacts.append(
                            {
                                "category": "replica_netvar",
                                "api": f"{comp}_replica.{nv}",
                                "change_type": "changed",
                                "severity": "warning",
                                "file": rel_path,
                                "line": line_no,
                                "snippet": snippet,
                                "detail": f"Netvar changed: {info.get('old_type')} -> {info.get('new_type')}",
                            }
                        )

            for m in prefab_re.finditer(line_text):
                pf = m.group(2)
                if pf in removed_prefabs:
                    impacts.append(
                        {
                            "category": "prefab",
                            "api": pf,
                            "change_type": "removed",
                            "severity": "breaking",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Prefab '{pf}' removed in new build.",
                        }
                    )

            for m in event_re.finditer(line_text):
                ev = m.group(2)
                if ev in removed_events:
                    impacts.append(
                        {
                            "category": "event",
                            "api": ev,
                            "change_type": "removed",
                            "severity": "warning",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Event '{ev}' no longer emitted/handled in vanilla scripts.",
                        }
                    )

            for m in action_re.finditer(line_text):
                act = m.group(1)
                if act in removed_actions:
                    impacts.append(
                        {
                            "category": "action",
                            "api": f"ACTIONS.{act}",
                            "change_type": "removed",
                            "severity": "breaking",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Action 'ACTIONS.{act}' removed in new build.",
                        }
                    )
                elif act in changed_actions:
                    impacts.append(
                        {
                            "category": "action",
                            "api": f"ACTIONS.{act}",
                            "change_type": "changed",
                            "severity": "warning",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"Action 'ACTIONS.{act}' options changed.",
                        }
                    )

            for m in rpc_re.finditer(line_text):
                full_rpc = f"{m.group(1)}.{m.group(2)}"
                if full_rpc in removed_rpcs:
                    impacts.append(
                        {
                            "category": "rpc",
                            "api": full_rpc,
                            "change_type": "removed",
                            "severity": "breaking",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"RPC '{full_rpc}' removed in new build.",
                        }
                    )
                elif full_rpc in changed_rpcs:
                    ch = changed_rpcs[full_rpc]
                    impacts.append(
                        {
                            "category": "rpc",
                            "api": full_rpc,
                            "change_type": "signature_changed",
                            "severity": "warning",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "detail": f"RPC params changed: ({ch['old_params']}) -> ({ch['new_params']})",
                        }
                    )

    return impacts


def diff_snapshots(
    old_snap: dict[str, Any],
    new_snap: dict[str, Any],
    mod_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Compare two captured API snapshots and optionally scan a Mod directory."""
    comp_add, comp_rem, cm_add, cm_rem, cm_chg = _diff_component_like(
        old_snap.get("components", {}), new_snap.get("components", {})
    )
    rep_add, rep_rem, rm_add, rm_rem, rm_chg = _diff_component_like(
        old_snap.get("replicas", {}), new_snap.get("replicas", {})
    )

    # Netvar diff across shared replicas
    nv_add: list[dict[str, Any]] = []
    nv_rem: list[dict[str, Any]] = []
    nv_chg: list[dict[str, Any]] = []
    old_reps = old_snap.get("replicas", {})
    new_reps = new_snap.get("replicas", {})
    for comp in sorted(set(old_reps) & set(new_reps)):
        onv = old_reps[comp].get("netvars", {})
        nnv = new_reps[comp].get("netvars", {})
        for k in sorted(set(nnv) - set(onv)):
            nv_add.append({"component": comp, "netvar": k, **nnv[k], "file": new_reps[comp].get("file")})
        for k in sorted(set(onv) - set(nnv)):
            nv_rem.append({"component": comp, "netvar": k, **onv[k], "file": old_reps[comp].get("file")})
        for k in sorted(set(onv) & set(nnv)):
            if onv[k].get("type") != nnv[k].get("type") or onv[k].get("event") != nnv[k].get("event"):
                nv_chg.append(
                    {
                        "component": comp,
                        "netvar": k,
                        "old_type": onv[k].get("type"),
                        "new_type": nnv[k].get("type"),
                        "old_event": onv[k].get("event"),
                        "new_event": nnv[k].get("event"),
                    }
                )

    old_pref = set(old_snap.get("prefabs", {}))
    new_pref = set(new_snap.get("prefabs", {}))
    pref_add = sorted(new_pref - old_pref)
    pref_rem = sorted(old_pref - new_pref)

    old_ev = set(old_snap.get("events", {}))
    new_ev = set(new_snap.get("events", {}))
    ev_add = sorted(new_ev - old_ev)
    ev_rem = sorted(old_ev - new_ev)

    old_act = old_snap.get("actions", {})
    new_act = new_snap.get("actions", {})
    act_add = sorted(set(new_act) - set(old_act))
    act_rem = sorted(set(old_act) - set(new_act))
    act_chg: list[dict[str, Any]] = []
    for k in sorted(set(old_act) & set(new_act)):
        o_attrs = {f: old_act[k].get(f) for f in ("priority", "distance", "mount_valid")}
        n_attrs = {f: new_act[k].get(f) for f in ("priority", "distance", "mount_valid")}
        if o_attrs != n_attrs:
            act_chg.append({"action": k, "old": o_attrs, "new": n_attrs})

    old_rpc = old_snap.get("rpcs", {})
    new_rpc = new_snap.get("rpcs", {})
    rpc_add = sorted(set(new_rpc) - set(old_rpc))
    rpc_rem = sorted(set(old_rpc) - set(new_rpc))
    rpc_chg: list[dict[str, Any]] = []
    for k in sorted(set(old_rpc) & set(new_rpc)):
        op = old_rpc[k].get("params", "")
        np = new_rpc[k].get("params", "")
        if op != np:
            rpc_chg.append({"rpc": k, "old_params": op, "new_params": np})

    old_files = old_snap.get("files", {})
    new_files = new_snap.get("files", {})
    files_add = sorted(set(new_files) - set(old_files))
    files_rem = sorted(set(old_files) - set(new_files))
    files_mod = sorted(k for k in (set(old_files) & set(new_files)) if old_files[k] != new_files[k])

    result: dict[str, Any] = {
        "old_build": old_snap.get("build"),
        "new_build": new_snap.get("build"),
        "old_sha256": old_snap.get("scripts_sha256"),
        "new_sha256": new_snap.get("scripts_sha256"),
        "components": {
            "added": comp_add,
            "removed": comp_rem,
            "methods_added": cm_add,
            "methods_removed": cm_rem,
            "methods_changed": cm_chg,
        },
        "replicas": {
            "added": rep_add,
            "removed": rep_rem,
            "methods_added": rm_add,
            "methods_removed": rm_rem,
            "methods_changed": rm_chg,
            "netvars_added": nv_add,
            "netvars_removed": nv_rem,
            "netvars_changed": nv_chg,
        },
        "prefabs": {"added": pref_add, "removed": pref_rem},
        "events": {"added": ev_add, "removed": ev_rem},
        "actions": {"added": act_add, "removed": act_rem, "changed": act_chg},
        "rpcs": {"added": rpc_add, "removed": rpc_rem, "changed": rpc_chg},
        "files": {"added": files_add, "removed": files_rem, "modified": files_mod},
        "mod_impacts": [],
    }

    if mod_dir is not None:
        result["mod_impacts"] = _scan_mod_impacts(Path(mod_dir).expanduser().resolve(), result)

    result["summary"] = {
        "components_added": len(comp_add),
        "components_removed": len(comp_rem),
        "component_methods_added": len(cm_add),
        "component_methods_removed": len(cm_rem),
        "component_methods_changed": len(cm_chg),
        "replicas_added": len(rep_add),
        "replicas_removed": len(rep_rem),
        "replica_methods_added": len(rm_add),
        "replica_methods_removed": len(rm_rem),
        "replica_methods_changed": len(rm_chg),
        "replica_netvars_added": len(nv_add),
        "replica_netvars_removed": len(nv_rem),
        "replica_netvars_changed": len(nv_chg),
        "prefabs_added": len(pref_add),
        "prefabs_removed": len(pref_rem),
        "events_added": len(ev_add),
        "events_removed": len(ev_rem),
        "actions_added": len(act_add),
        "actions_removed": len(act_rem),
        "actions_changed": len(act_chg),
        "rpcs_added": len(rpc_add),
        "rpcs_removed": len(rpc_rem),
        "rpcs_changed": len(rpc_chg),
        "files_added": len(files_add),
        "files_removed": len(files_rem),
        "files_modified": len(files_mod),
        "mod_impacts_count": len(result["mod_impacts"]),
    }
    return result


def diff_snapshot_files(
    old_json: str | os.PathLike[str],
    new_json: str | os.PathLike[str],
    mod_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Load two snapshot JSON files from disk and diff them."""
    old_snap = json.loads(Path(old_json).expanduser().read_text(encoding="utf-8"))
    new_snap = json.loads(Path(new_json).expanduser().read_text(encoding="utf-8"))
    return diff_snapshots(old_snap, new_snap, mod_dir=mod_dir)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DST API snapshot capture and cross-version diff engine.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_cap = sub.add_parser("capture", help="Capture API snapshot from scripts.zip to JSON.")
    p_cap.add_argument("--out", required=True, help="Output snapshot JSON file path.")
    p_cap.add_argument("--zip", dest="zip_path", help="Explicit path to scripts.zip.")
    p_cap.add_argument("--game-home", dest="game_home", help="Explicit DST installation directory.")
    p_cap.add_argument("--json", action="store_true", help="Print capture summary as JSON.")

    p_diff = sub.add_parser("diff", help="Diff two API snapshots and optionally scan a Mod directory.")
    p_diff.add_argument("old_json", help="Baseline snapshot JSON path.")
    p_diff.add_argument("new_json", help="Target snapshot JSON path.")
    p_diff.add_argument("--mod-dir", help="Optional Mod directory to cross-scan for affected call sites.")
    p_diff.add_argument("--out", help="Optional output file path for diff JSON.")
    p_diff.add_argument("--json", action="store_true", help="Print diff result as JSON.")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    try:
        if _IMPORT_ERROR:
            raise _IMPORT_ERROR
        if args.command == "capture":
            snap = capture_snapshot(out_path=args.out, zip_path=args.zip_path, game_home=args.game_home)
            summary = {"out": str(Path(args.out).expanduser().resolve()), "build": snap["build"],
                       "scripts_sha256": snap["scripts_sha256"], "counts": snap["counts"]}
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0
        if args.command == "diff":
            res = diff_snapshot_files(args.old_json, args.new_json, mod_dir=args.mod_dir)
            if args.out:
                out_file = Path(args.out).expanduser().resolve()
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            summary = res if args.json else {"old_build": res["old_build"], "new_build": res["new_build"], "summary": res["summary"], "mod_impacts": res["mod_impacts"]}
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0
        return 1
    except (FileNotFoundError, ImportError, OSError, ValueError, zipfile.BadZipFile) as exc:
        code = "ENV_MISSING_GAME_FILES" if args.command == "capture" else "ENV_MISSING_SNAPSHOT_FILES"
        hint = ("Provide --zip <scripts.zip> or --game-home <DST_ROOT>, or set DST_GAME_HOME."
                if args.command == "capture" else "Provide readable snapshot JSON files and a valid --mod-dir.")
        print(json.dumps({"ok": False, "status": "UNKNOWN", "code": code, "error": str(exc), "hint": hint}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

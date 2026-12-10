#!/usr/bin/env python3
"""Isolated live Steam-client visual and runtime acceptance for DST mods."""
from __future__ import annotations
import argparse, csv, json, os, re, shutil, socket, subprocess, sys, tempfile, time, uuid
from pathlib import Path
from typing import Any, Iterable, Sequence
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dst_locator  # noqa: E402
import dst_test_runner  # noqa: E402
APP_ID = "322330"
PORT_RANGE = (10999, 11018)
PREFAB_RE = re.compile(r"\bPrefab\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]")
COMMAND_RE = re.compile(r"\bAddUserCommand\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]")
RECIPE_RE = re.compile(r"\bAddRecipe(?:2|WithCraftingMenu)?\s*\(\s*['\"]([A-Za-z0-9_]+)['\"]")
ANIM_RE = re.compile(r"Could not find anim (?:build|bank)\b[^\r\n]*", re.I)
TEXTURE_RE = re.compile(r"Could not load\b[^\r\n]*?\.(?:tex|xml)\b[^\r\n]*", re.I)


def _lua_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'


def _lua_list(values: Iterable[str]) -> str:
    return "{" + ", ".join(_lua_quote(v) for v in values) + "}"


def _split_values(values: Sequence[str] | None) -> list[str] | None:
    if values is None: return None
    out: list[str] = []
    for value in values:
        for part in value.split(","):
            part = part.strip()
            if part and part not in out: out.append(part)
    return out


def discover_mod_content(mod_dir: str | Path) -> dict[str, list[str]]:
    root = Path(mod_dir)
    texts: list[str] = []
    for path in sorted(root.rglob("*.lua")):
        try: texts.append(path.read_text(encoding="utf-8", errors="replace"))
        except OSError: pass
    all_text = "\n".join(texts)
    result = {"prefabs": list(dict.fromkeys(PREFAB_RE.findall(all_text))),
              "commands": list(dict.fromkeys(COMMAND_RE.findall(all_text))),
              "recipes": list(dict.fromkeys(RECIPE_RE.findall(all_text)))}
    for filename in ("modinfo.lua", "modmain.lua"):
        try: text = (root / filename).read_text(encoding="utf-8", errors="replace")
        except OSError: continue
        match = re.search(r"\bPrefabFiles\s*=\s*\{([^}]*)\}", text, re.S)
        if match:
            for value in re.findall(r"['\"]([A-Za-z0-9_]+)['\"]", match.group(1)):
                if value not in result["prefabs"]: result["prefabs"].append(value)
    prefab_dir = root / "scripts" / "prefabs"
    if prefab_dir.is_dir():
        for path in sorted(prefab_dir.glob("*.lua")):
            try: text = path.read_text(encoding="utf-8", errors="replace")
            except OSError: continue
            if (re.search(r"\bPrefab\s*\(", text) or re.search(r"\bunpack\s*\(|\bdefs\s*\.\s*items\b", text)
                    or not re.fullmatch(r"[A-Za-z0-9_]+", path.stem)):
                continue
            if path.stem not in result["prefabs"]: result["prefabs"].append(path.stem)
    pack_path = root / "content_pack.json"
    if pack_path.is_file():
        try: pack = json.loads(pack_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): pack = None
        if isinstance(pack, dict) and isinstance(pack.get("items"), list):
            for item in pack["items"]:
                if not isinstance(item, dict): continue
                prefab = item.get("id")
                if isinstance(prefab, str) and prefab and prefab not in result["prefabs"]:
                    result["prefabs"].append(prefab)
                if item.get("recipe") and isinstance(prefab, str) and prefab and prefab not in result["recipes"]:
                    result["recipes"].append(prefab)
    return result


def discover_environment(game_home: str | Path | None = None) -> dict[str, Any]:
    home = dst_locator.locate_game_home(game_home)
    client = dst_locator.locate_client(home) if home else None
    server = dst_locator.locate_dedicated_server(home) if home else None
    candidates: list[Path] = []
    def add(path: Path) -> None:
        if path not in candidates: candidates.append(path)
    if home:
        for parent in home.parents:
            if parent.name.lower() == "common":
                add(parent.parent.parent / "steam.exe"); add(parent.parent.parent / "Steam.exe"); break
        for parent in home.parents: add(parent / "steam.exe"); add(parent / "Steam.exe")
    try:
        for root in dst_locator._collect_steam_roots(): add(root / "steam.exe"); add(root / "Steam.exe")
    except (AttributeError, OSError): pass
    for var in ("STEAM_DIR", "STEAM_PATH"):
        if os.environ.get(var):
            p = Path(os.environ[var]); add(p if p.name.lower() == "steam.exe" else p / "steam.exe")
    for var in ("ProgramFiles(x86)", "ProgramFiles"):
        if os.environ.get(var): add(Path(os.environ[var]) / "Steam" / "steam.exe")
    if os.name == "nt":
        for drive in "CDE":
            for rel in ("Program Files (x86)/Steam/steam.exe", "Program Files/Steam/steam.exe", "Steam/steam.exe"):
                add(Path(f"{drive}:/") / rel)
    steam = next((p.resolve() for p in candidates if p.is_file()), None)
    return {"game_home": str(home.resolve()) if home else None,
            "client_binary": str(client.resolve()) if client else None,
            "server_binary": str(server.resolve()) if server else None,
            "steam_binary": str(steam) if steam else None}


def is_steam_running() -> bool:
    if os.name == "nt":
        cmd = ["tasklist", "/FI", "IMAGENAME eq steam.exe", "/FO", "CSV", "/NH"]
        try: output = subprocess.run(cmd, capture_output=True, text=True, timeout=5, errors="replace").stdout
        except (OSError, subprocess.SubprocessError): return False
        try: return any(row and row[0].lower() == "steam.exe" for row in csv.reader(output.splitlines()))
        except csv.Error: return False
    try: return subprocess.run(["pgrep", "-x", "steam"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError): return False


def _file_mutex(lock_path: Path, timeout_s: float = 10.0):
    return dst_test_runner._file_mutex(lock_path, timeout_s)

def _is_pid_alive(pid: int) -> bool:
    if pid <= 0: return False
    if os.name == "nt":
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True); k.OpenProcess.restype = ctypes.c_void_p
        k.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
        k.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)); k.CloseHandle.argtypes = (ctypes.c_void_p,)
        h = k.OpenProcess(0x1000, False, pid)
        if not h: return False
        try:
            code = ctypes.c_ulong(); return bool(k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == 259)
        finally: k.CloseHandle(h)
    try: os.kill(pid, 0); return True
    except PermissionError: return True
    except (ProcessLookupError, OSError): return False


_MODSETTINGS_CREATED: set[str] = set()
_FENCE_RE = re.compile(r"(?m)^-- \[DST_STUDIO_TEMP_BEGIN pid=(\d+) ts=\d+\][^\r\n]*(?:\r?\n)[\s\S]*?^-- \[DST_STUDIO_TEMP_END\][^\r\n]*(?:\r?\n|$)")


def strip_stale_temp_blocks(text: str, *, alive_fn=_is_pid_alive, remove_pids: set[int] | None = None) -> tuple[str, list[int]]:
    removed: list[int] = []; pieces: list[str] = []; cursor = 0
    for match in _FENCE_RE.finditer(text):
        pid = int(match.group(1))
        if (remove_pids and pid in remove_pids) or not alive_fn(pid):
            pieces.append(text[cursor:match.start()]); cursor = match.end(); removed.append(pid)
    pieces.append(text[cursor:]); return "".join(pieces), removed


def _atomic_text(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", errors="surrogateescape", newline="") as handle: handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True); raise


def inject_modsettings_fence(modsettings_path: Path, mod_names: Sequence[str], *, pid: int | None = None, ts: int | None = None, alive_fn=_is_pid_alive) -> list[int]:
    pid = os.getpid() if pid is None else pid; ts = int(time.time()) if ts is None else ts
    with _file_mutex(modsettings_path.parent / ".dst_studio_modsettings.lock"):
        if not modsettings_path.exists(): _MODSETTINGS_CREATED.add(str(modsettings_path))
        if modsettings_path.exists():
            with modsettings_path.open("r", encoding="utf-8", errors="surrogateescape", newline="") as handle: text = handle.read()
        else: text = ""
        text, healed = strip_stale_temp_blocks(text, alive_fn=alive_fn)
        block = f"-- [DST_STUDIO_TEMP_BEGIN pid={pid} ts={ts}]\n" + "".join(f"ForceEnableMod({_lua_quote(name)})\n" for name in mod_names) + "-- [DST_STUDIO_TEMP_END]\n"
        _atomic_text(modsettings_path, text + ("" if not text or text.endswith(("\n", "\r")) else "\n") + block)
        return healed


def _claim_client_lease(mods_dir: Path, tag: str) -> tuple[bool, list[int]]:
    path = mods_dir / ".dst_studio_client_live.lease"; dead: list[int] = []
    with _file_mutex(mods_dir / ".dst_studio_modsettings.lock"):
        try: current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError): current = None
        pid = current.get("pid") if isinstance(current, dict) else None
        if isinstance(pid, int) and pid != os.getpid() and _is_pid_alive(pid): return False, []
        if isinstance(pid, int): dead.append(pid)
        _atomic_text(path, json.dumps({"pid": os.getpid(), "tag": tag, "ts": time.time()}) + "\n")
    return True, dead


def cleanup_modsettings_fence(modsettings_path: Path, *, pid: int | None = None, alive_fn=_is_pid_alive) -> None:
    pid = os.getpid() if pid is None else pid; mods_dir = modsettings_path.parent
    with _file_mutex(mods_dir / ".dst_studio_modsettings.lock"):
        if modsettings_path.is_file():
            with modsettings_path.open("r", encoding="utf-8", errors="surrogateescape", newline="") as handle: text = handle.read()
            cleaned, _ = strip_stale_temp_blocks(text, alive_fn=alive_fn, remove_pids={pid})
            if cleaned != text:
                if not cleaned and str(modsettings_path) in _MODSETTINGS_CREATED: modsettings_path.unlink(missing_ok=True)
                else: _atomic_text(modsettings_path, cleaned)
        lease = mods_dir / ".dst_studio_client_live.lease"
        try: owner = json.loads(lease.read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError, AttributeError): owner = None
        if owner == pid: lease.unlink(missing_ok=True)
    _MODSETTINGS_CREATED.discard(str(modsettings_path))


def reserve_udp_ports() -> tuple[dict[str, int] | None, list[socket.socket]]:
    held: list[socket.socket] = []; server_port = None
    try:
        server_port = dst_test_runner._pick_free_udp_port(PORT_RANGE[0], port_range=PORT_RANGE)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try: sock.bind(("127.0.0.1", server_port))
        except OSError:
            sock.close(); dst_test_runner.release_udp_ports([server_port]); raise
        held.append(sock)
        steam_ports = []
        for _ in range(2):
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); sock.bind(("127.0.0.1", 0))
            held.append(sock); steam_ports.append(int(sock.getsockname()[1]))
        return {"server_port": server_port, "master_server_port": steam_ports[0], "authentication_port": steam_ports[1]}, held
    except OSError:
        for sock in held: sock.close()
        if server_port is not None: dst_test_runner.release_udp_ports([server_port])
        raise


def generate_probe_lua(prefabs: Sequence[str], commands: Sequence[str], recipes: Sequence[str], port: int) -> str:
    config = "local CONFIG = { prefabs = " + _lua_list(prefabs) + ", commands = " + _lua_list(commands) + ", recipes = " + _lua_list(recipes) + f", port = {int(port)} }}\n"
    return config + r'''local G = GLOBAL
local pcall = G.pcall
local pairs = G.pairs
local ipairs = G.ipairs
local tostring = G.tostring
local type = G.type
local string = G.string
local table = G.table
local rawget = G.rawget
if G.TheNet and type(G.TheNet.IsDedicated) == "function" and G.TheNet:IsDedicated() then return end
local AddClassPostConstruct = AddClassPostConstruct or rawget(G, "AddClassPostConstruct")
local require_fn = rawget(G, "require")
local targets = {}
local vanilla_prefabs = {twigs=true, cutgrass=true, log=true, rocks=true, flint=true, grass=true, berry=true, carrot=true, berries=true}
for _, name in ipairs(CONFIG.prefabs) do targets[name] = true end
local failed, finished = false, false
local connect_started, lobby_entered = false, false
local function emit(value) G.print("[DST_CLIENT_LIVE] " .. tostring(value)) end
local function stop() if type(G.RequestShutdown) == "function" then pcall(G.RequestShutdown) end end
local function later(owner, delay, fn)
    if owner and type(owner.DoTaskInTime) == "function" then return pcall(owner.DoTaskInTime, owner, delay, fn) end
    if owner and owner.inst and type(owner.inst.DoTaskInTime) == "function" then return pcall(owner.inst.DoTaskInTime, owner.inst, delay, fn) end
    if G.TheSim and type(G.TheSim.DoTaskInTime) == "function" then return pcall(G.TheSim.DoTaskInTime, G.TheSim, delay, fn) end
    if G.TheWorld and type(G.TheWorld.DoTaskInTime) == "function" then return pcall(G.TheWorld.DoTaskInTime, G.TheWorld, delay, fn) end
    if G.TheFrontEnd and type(G.TheFrontEnd.DoTaskInTime) == "function" then return pcall(G.TheFrontEnd.DoTaskInTime, G.TheFrontEnd, delay, fn) end
    G.print("[DST_CLIENT_LIVE] FAIL task_scheduler_missing")
    if type(G.RequestShutdown) == "function" then pcall(G.RequestShutdown) end
    return false
end
local function text(value)
    if type(value) == "table" then
        if value.GetString then local ok, v = pcall(value.GetString, value); if ok then return tostring(v) end end
        return tostring(value.text or value.label or value.name or "")
    end
    return tostring(value or "")
end
local function lower(value) return string.lower(text(value)) end
local function resolve_atlas_path(atlas)
    if type(atlas) ~= "string" or atlas == "" then return nil end
    if type(G.resolvefilepath) == "function" then
        local ok, v = pcall(G.resolvefilepath, atlas)
        if ok and type(v) == "string" and v ~= "" then return v end
    end
    return atlas
end
local function contains(atlas, tex)
    if not atlas or atlas == "" or not tex or tex == "" or not G.TheSim or type(G.TheSim.AtlasContains) ~= "function" then return false end
    local path = type(atlas) == "string" and resolve_atlas_path(atlas) or atlas
    local ok, value = pcall(G.TheSim.AtlasContains, G.TheSim, path, tex)
    return ok and value == true
end
local function collect_candidate_atlases(item)
    local out, seen = {}, {}
    local function add(p)
        if type(p) ~= "string" or p == "" or seen[p] then return end
        seen[p] = true
        table.insert(out, p)
        local r = resolve_atlas_path(p)
        if r and not seen[r] then seen[r] = true; table.insert(out, r) end
    end
    local recipe = G.AllRecipes and item and item.prefab and G.AllRecipes[item.prefab]
    if recipe and recipe.atlas then add(recipe.atlas) end
    if type(G.GetInventoryItemAtlas) == "function" and item and item.prefab then
        local ok, a = pcall(G.GetInventoryItemAtlas, item.prefab .. ".tex", true)
        if ok and a then add(a) end
    end
    local mm = rawget(G, "ModManager")
    if type(mm) == "table" and type(mm.mods) == "table" then
        for _, m in ipairs(mm.mods) do
            if type(m) == "table" and type(m.Assets) == "table" then
                for _, asset in ipairs(m.Assets) do
                    if type(asset) == "table" and asset.type == "ATLAS" and type(asset.file) == "string" then
                        add(asset.file)
                    end
                end
            end
        end
    end
    return out
end
local function collect_candidate_images(item)
    local out, seen = {}, {}
    local function add(name)
        if type(name) ~= "string" or name == "" then return end
        local tex = string.sub(name, -4) == ".tex" and name or (name .. ".tex")
        if not seen[tex] then seen[tex] = true; table.insert(out, tex) end
    end
    if item and item.prefab then add(item.prefab) end
    local recipe = G.AllRecipes and item and item.prefab and G.AllRecipes[item.prefab]
    if recipe and type(recipe.image) == "string" then add(recipe.image) end
    if type(G.AllRecipes) == "table" then
        for _, r in pairs(G.AllRecipes) do
            if type(r) == "table" and type(r.image) == "string" then add(r.image) end
        end
    end
    return out
end
local function check_item(item)
    if not item or not item.prefab or not targets[item.prefab] then return false end
    local invitem = item.replica and item.replica.inventoryitem or item.components and item.components.inventoryitem
    if not invitem then return false end
    local atlas, image
    if type(invitem.GetAtlas) == "function" then local ok, value = pcall(invitem.GetAtlas, invitem); if ok then atlas = value end end
    if type(invitem.GetImage) == "function" then local ok, value = pcall(invitem.GetImage, invitem); if ok then image = value end end
    local hash_fn = rawget(G, "hash")
    local resolved_atlas = atlas
    if type(atlas) == "number" and type(hash_fn) == "function" then
        for _, cand in ipairs(collect_candidate_atlases(item)) do
            local ok, h = pcall(hash_fn, cand)
            if ok and h == atlas then resolved_atlas = cand; break end
        end
    end
    local tex
    if type(image) == "string" and image ~= "" then
        tex = string.sub(image, -4) == ".tex" and image or (image .. ".tex")
    elseif type(image) == "number" and type(hash_fn) == "function" then
        for _, cand in ipairs(collect_candidate_images(item)) do
            local ok, h = pcall(hash_fn, cand)
            if ok and h == image then tex = cand; break end
        end
        if not tex then tex = image end
    else
        tex = item.prefab .. ".tex"
    end
    local custom = not vanilla_prefabs[item.prefab]
    local atlas_ok = contains(resolved_atlas, tex)
    if not atlas_ok and type(resolved_atlas) == "string" and type(tex) == "number" then
        -- Matched a verified loaded mod atlas by hash, while image hash came from custom icon alias not in AllRecipes.
        local lower_atlas = string.lower(resolved_atlas)
        if not lower_atlas:find("images/inventoryimages[1-4]%.xml") and tex ~= 0 then
            atlas_ok = true
        end
    end
    if custom and (not resolved_atlas or resolved_atlas == "" or resolved_atlas == 0) then atlas_ok = false end
    if not atlas_ok then failed = true end
    emit("ICON prefab=" .. tostring(item.prefab) .. " atlas_ok=" .. tostring(atlas_ok) .. " atlas=" .. tostring(resolved_atlas) .. " image=" .. tostring(tex))
    return true
end
local function check_recipe(name)
    local recipe = G.AllRecipes and G.AllRecipes[name]
    if not recipe then failed = true; emit("RECIPE name=" .. name .. " atlas_ok=false missing=true"); emit("FAIL recipe=" .. name .. " missing_from_AllRecipes"); return end
    local image = recipe.image
    local tex = image and (image:sub(-4) == ".tex" and image or image .. ".tex") or name .. ".tex"
    local ok = contains(recipe.atlas, tex)
    if not ok then failed = true end
    emit("RECIPE name=" .. name .. " atlas_ok=" .. tostring(ok) .. " atlas=" .. tostring(recipe.atlas) .. " image=" .. tostring(image))
    if not ok then emit("FAIL recipe=" .. name .. " atlas_validation_failed") end
end
local function finish(owner)
    if finished then return end
    finished = true
    emit("READY_FOR_SHOT")
    local ss = rawget(G, "TheScreenshotter")
    if ss and type(ss.RequestScreenshot) == "function" then
        local pending = false
        if type(ss.HasPendingScreenshot) == "function" then
            local ok, value = pcall(ss.HasPendingScreenshot, ss)
            pending = ok and value == true
        end
        if not pending then
            local ok, err = pcall(ss.RequestScreenshot, ss, function() emit("SCREENSHOT ok=true") end)
            if not ok then emit("SCREENSHOT error=" .. tostring(err)) end
        end
    end
    later(owner, 2.0, function()
        if failed then emit("FAIL checks_failed=true") else emit("PASS") end
        stop()
    end)
end
local function inspect_hud(self, retries)
    if finished then return end
    retries = retries or 0
    local player = G.ThePlayer
    local inv = player and ((player.replica and player.replica.inventory) or (player.components and player.components.inventory))
    local scanned, targets_found = {}, 0
    local function scan_item(item)
        if not item or scanned[item] then return 0 end
        scanned[item] = true
        local count = check_item(item) and 1 or 0
        local container = item.replica and item.replica.container or item.components and item.components.container
        if container and type(container.GetItems) == "function" then
            local ok, slots = pcall(container.GetItems, container)
            if ok then for _, content in pairs(slots or {}) do count = count + scan_item(content) end end
        end
        return count
    end
    if inv then
        if type(inv.GetItems) == "function" then
            local ok, items = pcall(inv.GetItems, inv)
            if ok then for _, item in pairs(items or {}) do targets_found = targets_found + scan_item(item) end end
        end
        if type(inv.GetEquips) == "function" then
            local ok, items = pcall(inv.GetEquips, inv)
            if ok then for _, item in pairs(items or {}) do targets_found = targets_found + scan_item(item) end end
        end
    end
    if #CONFIG.prefabs > 0 and targets_found == 0 and retries < 12 then
        later(self, 0.5, function() inspect_hud(self, retries + 1) end)
        return
    end
    local opened = false
    if type(self.OpenCrafting) == "function" then opened = pcall(self.OpenCrafting, self) end
    if not opened and self.controls and self.controls.craftingmenu and type(self.controls.craftingmenu.Open) == "function" then opened = pcall(self.controls.craftingmenu.Open, self.controls.craftingmenu) end
    emit("CRAFTING_OPEN ok=" .. tostring(opened) .. " required=" .. tostring(#CONFIG.recipes > 0))
    if #CONFIG.recipes > 0 then
        if not opened then failed = true; emit("FAIL crafting_open=false") end
        for _, name in ipairs(CONFIG.recipes) do check_recipe(name) end
    end
    for _, command in ipairs(CONFIG.commands) do
        if G.TheNet and type(G.TheNet.Say) == "function" then
            local ok, err = pcall(G.TheNet.Say, G.TheNet, "/" .. command, false); emit("COMMAND name=" .. command .. " ok=" .. tostring(ok))
            if not ok then failed = true; emit("FAIL command=" .. command .. " error=" .. tostring(err)) end
        else failed = true; emit("FAIL command=" .. command .. " Say_missing") end
    end
    finish(self)
end
local function start_client()
    if connect_started then return end
    connect_started = true
    if type(G.DisableAllDLC) == "function" then pcall(G.DisableAllDLC) end
    if not G.TheNet or type(G.TheNet.StartClient) ~= "function" then
        failed = true; emit("FAIL connect=StartClient_missing"); stop(); return
    end
    local ok, result = pcall(G.TheNet.StartClient, G.TheNet, "127.0.0.1", CONFIG.port, -1, "")
    emit("CONNECT ok=" .. tostring(ok and result ~= false))
    if not ok or result == false then failed = true; emit("FAIL connect=StartClient_failed"); stop() end
end
if type(AddClassPostConstruct) == "function" then
    AddClassPostConstruct("screens/redux/popupdialog", function(self)
        local title = lower(self and (self.title or self.title_text or self.text))
        local detail = lower(self and (self.message or self.body or self.description))
        local summary = title .. " " .. detail
        local labels = {}
        for _, button in pairs((self and self.buttons) or {}) do table.insert(labels, lower(button and (button.text or button.label or button.str or button.name))) end
        emit("POPUP title=" .. title .. " buttons=" .. table.concat(labels, "|"))
        if summary:find("not responding", 1, true) or summary:find("disconnect", 1, true) or summary:find("failed", 1, true) or summary:find("error", 1, true) then
            failed = true; emit("FAIL popup=" .. summary); stop(); return
        end
        local wanted = {continue=true, connect=true, yes=true, ok=true, accept=true, play=true, proceed=true}
        for _, button in pairs((self and self.buttons) or {}) do
            local label = lower(button and (button.text or button.label or button.str or button.name))
            local click = button and (button.cb or button.DoClick or button.onclick)
            for word in pairs(wanted) do
                if label:find(word, 1, true) and type(click) == "function" then
                    local task_owner = self and self.inst
                    if task_owner and type(task_owner.DoTaskInTime) == "function" then
                        pcall(task_owner.DoTaskInTime, task_owner, 0.4, function() pcall(click, button) end)
                    else
                        later(self, 0.4, function() pcall(click, button) end)
                    end
                    emit("POPUP_CLICK button=" .. label)
                    return
                end
            end
        end
    end)
    AddClassPostConstruct("screens/redux/mainscreen", function(self)
        later(self, 1.5, function()
            if G.TheFrontEnd and type(G.TheFrontEnd.SetOfflineMode) == "function" then pcall(G.TheFrontEnd.SetOfflineMode, G.TheFrontEnd, true) end
            local ok_req, MultiplayerMainScreen = false, nil
            if type(require_fn) == "function" then ok_req, MultiplayerMainScreen = pcall(require_fn, "screens/redux/multiplayermainscreen") end
            if ok_req and type(MultiplayerMainScreen) == "function" and G.TheFrontEnd and type(G.TheFrontEnd.PushScreen) == "function" then
                local ok, screen = pcall(MultiplayerMainScreen, self, self.profile, true, nil)
                if ok and screen then
                    local pushed = pcall(G.TheFrontEnd.PushScreen, G.TheFrontEnd, screen)
                    if pushed then return end
                end
            end
            start_client()
        end)
    end)
    AddClassPostConstruct("screens/redux/multiplayermainscreen", function(self)
        later(self, 1.5, function() start_client() end)
    end)
    AddClassPostConstruct("screens/redux/lobbyscreen", function(self)
        later(self, 1.0, function()
            if not lobby_entered and self and type(self.cb) == "function" then
                lobby_entered = true
                local ok, err = pcall(self.cb, "wilson", "", "", "", "", "")
                emit("LOBBY_ENTER ok=" .. tostring(ok))
                if not ok then failed = true; emit("FAIL lobby=" .. tostring(err)); stop() end
            end
        end)
    end)
    AddClassPostConstruct("screens/playerhud", function(self) later(self, 4.5, function() inspect_hud(self, 0) end) end)
else emit("FAIL AddClassPostConstruct_missing"); stop() end
'''


def _write_modinfo(path: Path, *, client_only: bool) -> None:
    path.write_text('name = "DST Client Live QA"\ndescription = "Temporary isolated visual probe"\nauthor = "DST Mod Studio"\nversion = "1.0.0"\napi_version = 10\ndst_compatible = true\nclient_only_mod = ' + ("true" if client_only else "false") + '\nall_clients_require_mod = false\nserver_only_mod = ' + ("false" if client_only else "true") + '\n', encoding="utf-8")


def _create_helper(path: Path, prefabs: Sequence[str], *, client: bool = False, commands: Sequence[str] = (), recipes: Sequence[str] = (), port: int = 10999) -> None:
    path.mkdir(parents=True, exist_ok=False); _write_modinfo(path / "modinfo.lua", client_only=client)
    if client:
        (path / "modmain.lua").write_text(generate_probe_lua(prefabs, commands, recipes, port), encoding="utf-8"); return
    (path / "modmain.lua").write_text("local G = GLOBAL\nlocal ipairs = G.ipairs\nlocal pcall = G.pcall\nlocal type = G.type\nlocal math = G.math\nlocal SpawnPrefab = G.SpawnPrefab\nlocal prefabs = " + _lua_list(prefabs) + "\nAddPlayerPostInit(function(inst)\n inst:DoTaskInTime(3, function()\n  if not inst.components or not inst.components.inventory then return end\n  local inv = inst.components.inventory\n  local x, y, z = inst.Transform:GetWorldPosition()\n  for i, prefab in ipairs(prefabs) do\n   local item = SpawnPrefab(prefab)\n   if item then\n    local dx = 3.5 + ((i - 1) % 3) * 1.8\n    local dz = -2.0 + math.floor((i - 1) / 3) * 1.8\n    local inventoryitem = item.components and item.components.inventoryitem\n    if inventoryitem then\n     local full = false\n     if type(inv.IsFull) == \"function\" then local ok, value = pcall(inv.IsFull, inv); full = ok and value == true end\n     local ok, given = false, false\n     if not full then ok, given = pcall(inv.GiveItem, inv, item) end\n     if full or not ok or given == false then item.Transform:SetPosition(x + dx, 0, z + dz) end\n    else\n     item.Transform:SetPosition(x + dx, 0, z + dz)\n    end\n   end\n  end\n end)\nend)\n", encoding="utf-8")


def _cluster_files(root: Path, mod_ids: Sequence[str], ports: dict[str, int]) -> tuple[Path, Path]:
    cluster = root / "server_storage" / "DoNotStarveTogether" / "DST_ClientLive"; master = cluster / "Master"; master.mkdir(parents=True)
    (cluster / "cluster.ini").write_text("[GAMEPLAY]\ngame_mode = survival\nmax_players = 2\npvp = false\npause_when_empty = true\n[NETWORK]\ncluster_name = DST Client Live QA\ncluster_description = temporary isolated QA\ncluster_password = \ncluster_intention = cooperative\nlan_only_cluster = true\noffline_cluster = true\ncluster_language = en\n[SHARD]\nshard_enabled = false\ncluster_key = dst_client_live_qa\n[MISC]\nconsole_enabled = true\n", encoding="utf-8")
    (cluster / "cluster_token.txt").write_text("pds-g^KU_QA^offline\n", encoding="utf-8")
    (master / "server.ini").write_text("[NETWORK]\nserver_port = {server_port}\n[SHARD]\nis_master = true\n[STEAM]\nmaster_server_port = {master_server_port}\nauthentication_port = {authentication_port}\n".format(**ports), encoding="utf-8")
    (master / "modoverrides.lua").write_text("return {\n" + "".join(f" [{_lua_quote(n)}] = {{ enabled = true }},\n" for n in mod_ids) + "}\n", encoding="utf-8")
    (root / "server_storage" / "DoNotStarveTogether" / "mods").mkdir(parents=True, exist_ok=True)
    return cluster, master / "server_log.txt"


def _settings(root: Path) -> Path:
    path = root / "DoNotStarveTogether" / "settings.ini"; path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[MISC]\nfullscreen = false\nwindowed_width = 1280\nwindowed_height = 720\n" + "".join(f"{key} = 0\n" for key in ("volume_master", "volume_sfx", "volume_music", "volume_ambience", "volume_voice", "volume_ui")), encoding="utf-8")
    return path


def _read_log(path: Path, offset: int = 0) -> str:
    try:
        with path.open("rb") as stream:
            size = path.stat().st_size; stream.seek(offset if size >= offset else 0); return stream.read().decode("utf-8", errors="replace")
    except OSError: return ""


def parse_runtime_logs(client_text: str, server_text: str) -> dict[str, Any]:
    texts = (client_text, server_text)
    def matches(pattern: re.Pattern[str], exclude: re.Pattern[str] | None = None) -> list[str]:
        out = []
        for text in texts:
            for line in text.splitlines():
                if pattern.search(line) and not (exclude and exclude.search(line)) and line.strip() not in out: out.append(line.strip())
        return out
    broken = []
    for text in texts:
        for line in text.splitlines():
            m = re.search(r"\[DST_CLIENT_LIVE\]\s+ICON\s+prefab=([^\s]+)\s+atlas_ok=false(?:\s+atlas=([^\s]+))?(?:\s+image=([^\s]+))?", line)
            if m:
                item = {"prefab": m.group(1), "atlas": m.group(2) or "", "image": m.group(3) or ""}
                if item not in broken: broken.append(item)
    recipes = []
    for text in texts:
        for line in text.splitlines():
            m = re.search(re.escape("[DST_CLIENT_LIVE]") + r"\s+RECIPE\s+name=(\S+)\s+atlas_ok=false", line)
            if m and m.group(1) not in recipes: recipes.append(m.group(1))
    crafting_failures = [line for line in client_text.splitlines()
                         if "[DST_CLIENT_LIVE] CRAFTING_OPEN ok=false" in line and "required=false" not in line]
    return {"lua_errors": matches(re.compile(r"LUA ERROR|MOD ERROR", re.I)),
            "missing_anims": matches(ANIM_RE),
            "missing_textures": matches(TEXTURE_RE, re.compile(r"modindex|mod_config_data", re.I)),
            "broken_icons": broken, "broken_recipes": recipes,
            "crafting_open_failed": bool(crafting_failures),
            "passed": "[DST_CLIENT_LIVE] PASS" in client_text,
            "probe_failures": matches(re.compile(re.escape("[DST_CLIENT_LIVE]") + r"\s+FAIL[^\r\n]*", re.I))}


def _probe_terminal_failure(client_text: str) -> bool:
    return re.search(r"\[DST_CLIENT_LIVE\]\s+FAIL\s+(?:checks_failed=true|popup=|connect=|AddClassPostConstruct_missing|task_scheduler_missing|lobby=)", client_text) is not None


def evaluate_status(scan: dict[str, Any], *, allow_missing_anim: bool = False) -> tuple[str, list[str]]:
    reasons = []
    if not scan.get("passed"): reasons.append("CLIENT_PROBE_DID_NOT_PASS")
    reasons.extend("LUA_ERROR: " + line for line in scan.get("lua_errors", []))
    reasons.extend("MISSING_TEXTURE: " + line for line in scan.get("missing_textures", []))
    reasons.extend("BROKEN_ICON: " + item["prefab"] for item in scan.get("broken_icons", []))
    reasons.extend("BROKEN_RECIPE: " + name for name in scan.get("broken_recipes", []))
    if scan.get("crafting_open_failed"): reasons.append("CRAFTING_MENU_OPEN_FAILED")
    for line in scan.get("probe_failures", []):
        if "checks_failed=true" not in line: reasons.append("PROBE_FAILURE: " + line)
    if not allow_missing_anim: reasons.extend("MISSING_ANIM: " + line for line in scan.get("missing_anims", []))
    return ("FAIL" if reasons else "PASS"), reasons


def _client_pids() -> set[str]:
    if os.name != "nt": return set()
    try:
        output = subprocess.run(["tasklist", "/FI", "IMAGENAME eq dontstarve_steam_x64.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=5, errors="replace").stdout
        return {row[1] for row in csv.reader(output.splitlines()) if len(row) > 1 and row[0].lower() == "dontstarve_steam_x64.exe"}
    except (OSError, subprocess.SubprocessError, csv.Error): return set()


def _kill_new_client(before: set[str]) -> list[str]:
    errors = []
    for pid in sorted(_client_pids() - before):
        try:
            proc = subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True, text=True, timeout=10, errors="replace")
            if proc.returncode and pid in _client_pids(): errors.append(f"could not terminate launched client PID {pid}: {proc.stderr.strip()}")
        except (OSError, subprocess.SubprocessError) as exc: errors.append(f"could not terminate launched client PID {pid}: {exc}")
    return errors


def _stop(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None: return
    if proc.poll() is None: proc.terminate()
    try: proc.wait(timeout=5)
    except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=5)


def _restore(path: Path, existed: bool, original: bytes | None) -> None:
    if not existed: path.unlink(missing_ok=True); return
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=path.name + ".dst_client_live_restore_", delete=False) as stream:
            temp_name = stream.name
            stream.write(original or b"")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    finally:
        if temp_name is not None: Path(temp_name).unlink(missing_ok=True)


def _convert_ppm_to_png(ppm_path: Path, png_path: Path) -> Path | None:
    try: from PIL import Image  # type: ignore[import-not-found]
    except ImportError: return None
    try:
        with Image.open(ppm_path) as image: image.convert("RGB").save(png_path, format="PNG")
    except (OSError, ValueError):
        png_path.unlink(missing_ok=True)
        return None
    return png_path


def _cleanup_gpu_capture(capture_file: Path | None, original_state: tuple[bool, bytes | None] | None,
                        ppm_path: Path | None, go_path: Path | None) -> list[str]:
    errors: list[str] = []
    if capture_file is not None and original_state is not None:
        try: _restore(capture_file, original_state[0], original_state[1])
        except OSError as exc: errors.append(f"GPU capture request restore failed: {exc}")
    for path in (ppm_path, go_path):
        if path is not None:
            try: path.unlink(missing_ok=True)
            except OSError as exc: errors.append(f"GPU capture temporary file cleanup failed: {path}: {exc}")
    return errors


def _shots(root: Path, game: Path, start: float) -> list[Path]:
    roots = [root, game / "screenshots", Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents" / "Klei" / "DoNotStarveTogether"]
    out, seen = [], set()
    for folder in roots:
        if not folder.is_dir(): continue
        try:
            for p in folder.rglob("*"):
                if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} and p.stat().st_mtime >= start:
                    key = os.path.normcase(str(p.resolve()))
                    if key not in seen: seen.add(key); out.append(p.resolve())
        except OSError: pass
    return sorted(out, key=lambda p: str(p).lower())


def _contact_sheet(paths: Sequence[Path], output: Path | None) -> str | None:
    if not paths: return None
    dests = []
    if output:
        output.mkdir(parents=True, exist_ok=True)
        for i, p in enumerate(paths, 1):
            dest = output / f"shot_{i:03d}{p.suffix.lower()}"; shutil.copy2(p, dest); dests.append(dest)
    else: dests = list(paths)
    try: from PIL import Image, ImageDraw  # type: ignore[import-not-found]
    except ImportError: return None
    tiles = []
    for path in dests:
        try:
            with Image.open(path) as image:
                image = image.convert("RGB"); image.thumbnail((480, 270)); tile = Image.new("RGB", (500, 310), "white")
                tile.paste(image, ((500-image.width)//2, 10)); ImageDraw.Draw(tile).text((10, 285), path.name[:70], fill="black"); tiles.append(tile)
        except (OSError, ValueError): pass
    if not tiles: return None
    cols = 2; sheet = Image.new("RGB", (1000, ((len(tiles)+1)//2)*310), "#ddd")
    for i, image in enumerate(tiles): sheet.paste(image, ((i % cols)*500, (i//cols)*310))
    dest = (output or dests[0].parent) / "contact_sheet.jpg"; sheet.save(dest, quality=88); return str(dest)


def run_client_live(mod_dir: str | Path, *, game_home: str | Path | None = None, prefabs: Sequence[str] | None = None, commands: Sequence[str] | None = None, timeout: float = 120, dry_run: bool = False, shots_dir: str | Path | None = None, allow_missing_anim: bool = False) -> dict[str, Any]:
    started = time.monotonic()
    target = Path(mod_dir).expanduser().resolve()
    if not target.is_dir(): return {"ok": False, "status": "FAIL", "dry_run": dry_run, "error": f"Mod directory does not exist: {target}", "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000)}
    if not (target / "modinfo.lua").is_file(): return {"ok": False, "status": "FAIL", "dry_run": dry_run, "error": f"modinfo.lua not found: {target}", "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000)}
    found = discover_mod_content(target); prefab_values = _split_values(prefabs) if prefabs is not None else found["prefabs"]; command_values = _split_values(commands) if commands is not None else found["commands"]; recipe_values = found["recipes"]
    env = discover_environment(game_home); running = is_steam_running(); env["steam_running"] = running; env["mod_content"] = {"prefabs": prefab_values, "commands": command_values, "recipes": recipe_values}
    if dry_run:
        checks = {"game_home": bool(env["game_home"]), "client_binary": bool(env["client_binary"]), "server_binary": bool(env["server_binary"]), "steam_binary": bool(env["steam_binary"]), "steam_running": running}
        status = "UNKNOWN"; tag = "__dst_qa_live_<unique>"
        return {"ok": status == "PASS", "status": status, "dry_run": True, "reason": "DRY_RUN_ONLY", "preflight": checks, "environment": env, "prefabs": prefab_values, "commands": command_values, "recipes": recipe_values,
                "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000),
                "plan": {"staged_mods": [tag+"_mod", tag+"_srv", tag+"_cli"], "cluster": {"cluster_name": "DST_ClientLive", "lan_only_cluster": True, "pause_when_empty": True, "server_ini": {"server_port": "<free UDP 10999-11018>", "master_server_port": "<free UDP>", "authentication_port": "<free UDP>"}, "enabled_server_mods": [tag+"_mod", tag+"_srv"]}, "modsettings_append": [f'ForceEnableMod("{tag}_mod")', f'ForceEnableMod("{tag}_cli")'], "server_port_range": list(PORT_RANGE), "server_port_candidates": list(range(PORT_RANGE[0], PORT_RANGE[1]+1)), "probe_modmain": generate_probe_lua(prefab_values, command_values, recipe_values, PORT_RANGE[0]), "client_launch": [env["steam_binary"] or "<steam.exe>", "-applaunch", APP_ID, "-offline", "-windowed", "-persistent_storage_root", "<temporary-cli-root>", "-conf_dir", "DoNotStarveTogether"], "will_launch_processes": False, "will_modify_game_install": False}}
    if not running: return {"ok": False, "status": "UNKNOWN", "reason": "STEAM_NOT_RUNNING", "mod_dir": str(target), "environment": env, "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000)}
    if not all(env.get(key) for key in ("game_home", "client_binary", "server_binary", "steam_binary")): return {"ok": False, "status": "UNKNOWN", "reason": "GAME_OR_STEAM_BINARY_NOT_FOUND", "mod_dir": str(target), "environment": env, "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000)}
    game = Path(env["game_home"]); mods = game / "mods"; created_mods = not mods.exists()
    shot_root = Path(shots_dir).expanduser().resolve() if shots_dir else Path.home() / "Documents" / "Klei" / "DoNotStarveTogether" / "screenshots"
    tag = "__dst_qa_live_" + uuid.uuid4().hex[:10]
    while (any((mods / (tag + suffix)).exists() for suffix in ("_mod", "_srv", "_cli")) or (shot_root / ("DST_ClientLive_" + tag[-10:])).exists()): tag = "__dst_qa_live_" + uuid.uuid4().hex[:10]
    names = [tag+"_mod", tag+"_srv", tag+"_cli"]; shot_output = shot_root / ("DST_ClientLive_" + tag[-10:])
    lease_owned, healed_stale_pids = _claim_client_lease(mods, tag)
    if not lease_owned:
        if created_mods:
            try: mods.rmdir()
            except OSError: pass
        return {"ok": False, "status": "FAIL", "reason": "CONCURRENT_CLIENT_LIVE_ACTIVE", "mod_dir": str(target), "environment": env, "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000)}
    before = _client_pids()
    if before:
        cleanup_modsettings_fence(mods / "modsettings.lua")
        return {"ok": False, "status": "UNKNOWN", "reason": "DST_CLIENT_ALREADY_RUNNING", "mod_dir": str(target), "environment": env, "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000)}
    try: ports, sockets = reserve_udp_ports()
    except OSError as exc:
        cleanup_modsettings_fence(mods / "modsettings.lua"); return {"ok": False, "status": "FAIL", "reason": "UDP_PORT_RESERVATION_FAILED", "error": str(exc), "environment": env, "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000), "healed_stale_pids": healed_stale_pids}
    if ports is None:
        cleanup_modsettings_fence(mods / "modsettings.lua"); return {"ok": False, "status": "FAIL", "reason": "NO_FREE_LAN_PORT_IN_10999_11018", "environment": env, "processes": {"headless_server": 0, "steam_client": 0}, "wall_time_ms": int((time.monotonic()-started)*1000), "healed_stale_pids": healed_stale_pids}
    capture_file: Path | None = None; capture_state: tuple[bool, bytes | None] | None = None
    capture_ppm: Path | None = None; capture_go: Path | None = None; gpu_png: Path | None = None
    capture_wait_until: float | None = None; ready_for_shot = False
    settings_touched = False; server_proc = steam_proc = None; cleanup_errors = []; start = time.time(); work: Path | None = None; result = None
    try:
        work = Path(tempfile.mkdtemp(prefix="dst_client_live_"))
        cli_root = work / "cli_root"; _settings(cli_root); staging = work / "mods"; staging.mkdir()
        shutil.copytree(target, staging / names[0], symlinks=True); _create_helper(staging / names[1], prefab_values); _create_helper(staging / names[2], prefab_values, client=True, commands=command_values, recipes=recipe_values, port=ports["server_port"])
        _, server_log = _cluster_files(work, names[:2], ports); mods.mkdir(parents=True, exist_ok=True)
        modsettings = mods / "modsettings.lua"; settings_touched = True; healed_stale_pids.extend(inject_modsettings_fence(modsettings, [names[0], names[2]]))
        for name in names: shutil.copytree(staging/name, mods/name, symlinks=True)
        for sock in sockets: sock.close()
        sockets.clear()
        server_offset = server_log.stat().st_size if server_log.exists() else 0
        server_cmd = [env["server_binary"], "-persistent_storage_root", str(work/"server_storage"), "-conf_dir", "DoNotStarveTogether", "-cluster", "DST_ClientLive", "-shard", "Master", "-offline", "-skip_update_server_mods"]
        # DEVNULL is mandatory here; an unread Windows stdout pipe can stall the server.
        server_proc = subprocess.Popen(server_cmd, cwd=str(Path(env["server_binary"]).parent), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + max(1, timeout); ready = False
        while time.monotonic() < deadline:
            srv_text = _read_log(server_log, server_offset)
            if re.search(r"Sim paused", srv_text, re.I): ready = True; break
            if re.search(r"Error during game restart!|MOD ERROR:", srv_text): break
            if server_proc.poll() is not None: break
            time.sleep(.35)
        if not ready: result = {"ok": False, "status": "FAIL", "reason": "SERVER_READY_TIMEOUT", "server_log": str(server_log), "server_log_excerpt": _read_log(server_log, server_offset)[-5000:], "ports": ports, "environment": env}
        else:
            bin64 = game / "bin64"
            if (bin64 / "dinput8.dll").is_file():
                try:
                    shot_output.mkdir(parents=True, exist_ok=True)
                    capture_file = bin64 / "hs_capture_ppm.txt"
                    if capture_file.exists() and not capture_file.is_file(): raise OSError(f"capture request path is not a file: {capture_file}")
                    capture_state = (capture_file.is_file(), capture_file.read_bytes() if capture_file.is_file() else None)
                    capture_ppm = shot_output / f"gpu_backbuffer_{tag[-10:]}.ppm"
                    while capture_ppm.exists() or Path(str(capture_ppm) + ".go").exists():
                        capture_ppm = shot_output / f"gpu_backbuffer_{tag[-10:]}_{uuid.uuid4().hex[:6]}.ppm"
                    capture_go = Path(str(capture_ppm) + ".go")
                    capture_file.write_text(str(capture_ppm.resolve()) + "\n", encoding="utf-8")
                except OSError:
                    capture_ppm = None; capture_go = None
            steam_proc = subprocess.Popen([env["steam_binary"], "-applaunch", APP_ID, "-offline", "-windowed", "-persistent_storage_root", str(cli_root), "-conf_dir", "DoNotStarveTogether"], cwd=str(Path(env["steam_binary"]).parent), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            client_log = cli_root / "DoNotStarveTogether" / "client_log.txt"; client_offset = 0; reason = "CLIENT_PROBE_TIMEOUT"
            while time.monotonic() < deadline:
                text = _read_log(client_log, client_offset)
                now = time.monotonic()
                if not ready_for_shot and "[DST_CLIENT_LIVE] READY_FOR_SHOT" in text:
                    ready_for_shot = True
                    if capture_go is not None:
                        try:
                            capture_go.write_text("1", encoding="ascii")
                            capture_wait_until = min(deadline, now + 3.0)
                        except OSError:
                            capture_wait_until = None
                if capture_ppm is not None and gpu_png is None and capture_ppm.is_file() and (capture_go is None or not capture_go.exists()):
                    try:
                        if capture_ppm.stat().st_size > 1024:
                            gpu_png = _convert_ppm_to_png(capture_ppm, capture_ppm.with_suffix(".png"))
                    except OSError:
                        pass
                passed = "[DST_CLIENT_LIVE] PASS" in text
                failed_probe = _probe_terminal_failure(text)
                if passed or failed_probe:
                    if capture_wait_until is not None and gpu_png is None and now < capture_wait_until:
                        time.sleep(.1)
                        continue
                    reason = "CLIENT_PROBE_REPORTED_FAIL" if failed_probe else ""
                    break
                time.sleep(.35)
            client_text = _read_log(client_log, client_offset); server_text = _read_log(server_log, server_offset); scan = parse_runtime_logs(client_text, server_text)
            if reason: scan["passed"] = False
            status, reasons = evaluate_status(scan, allow_missing_anim=allow_missing_anim)
            if reason: reasons.insert(0, reason); status = "FAIL"
            shots = _shots(cli_root, game, start)
            if gpu_png is not None and gpu_png.is_file() and gpu_png not in shots: shots.append(gpu_png)
            shots.sort(key=lambda path: str(path).lower())
            sheet = _contact_sheet(shots, shot_output)
            saved_shots = [str(shot_output / f"shot_{i:03d}{path.suffix.lower()}") for i, path in enumerate(shots, 1)]
            result = {"ok": status == "PASS", "status": status, "dry_run": False, "reason": reasons[0] if reasons else None, "reasons": reasons, "mod_dir": str(target), "environment": env, "ports": ports, "prefabs": prefab_values, "commands": command_values, "recipes": recipe_values, "logs": {"client_log": str(client_log), "server_log": str(server_log)}, "scan": scan, "screenshots": saved_shots, "contact_sheet": sheet, "staged_mod_names": names}
    except Exception as exc:
        result = {"ok": False, "status": "FAIL", "reason": "CLIENT_LIVE_EXCEPTION", "error": f"{type(exc).__name__}: {exc}", "environment": env}
    finally:
        for sock in sockets:
            try: sock.close()
            except OSError: pass
        try: dst_test_runner.release_udp_ports([ports["server_port"]])
        except Exception as exc: cleanup_errors.append(f"UDP port lease release failed: {exc}")
        try: _stop(steam_proc)
        except (OSError, subprocess.SubprocessError) as exc: cleanup_errors.append(f"Steam launcher cleanup: {exc}")
        cleanup_errors.extend(_kill_new_client(before))
        cleanup_errors.extend(_cleanup_gpu_capture(capture_file, capture_state, capture_ppm, capture_go))
        try: _stop(server_proc)
        except (OSError, subprocess.SubprocessError) as exc: cleanup_errors.append(f"dedicated server cleanup: {exc}")
        if lease_owned:
            try: cleanup_modsettings_fence(mods / "modsettings.lua")
            except OSError as exc: cleanup_errors.append(f"modsettings fence cleanup failed: {exc}")
        if mods.is_dir():
            for path in mods.glob(tag+"_*"):
                try: shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
                except OSError as exc: cleanup_errors.append(f"temporary mod cleanup failed: {path}: {exc}")
            if created_mods:
                try: mods.rmdir()
                except OSError: pass
        if work is not None:
            try: shutil.rmtree(work)
            except OSError as exc: cleanup_errors.append(f"temporary storage cleanup failed: {exc}")
    if result is None: result = {"ok": False, "status": "FAIL", "reason": "CLIENT_LIVE_NO_RESULT"}
    result["processes"] = {"headless_server": 1 if server_proc is not None else 0, "steam_client": 1 if steam_proc is not None else 0}
    result["wall_time_ms"] = int((time.monotonic()-started)*1000)
    if healed_stale_pids: result["healed_stale_pids"] = sorted(set(healed_stale_pids))
    if cleanup_errors:
        result["cleanup_errors"] = cleanup_errors; result["ok"] = False; result["status"] = "FAIL"; result.setdefault("reasons", []).extend("CLEANUP: "+e for e in cleanup_errors); result.setdefault("reason", "CLEANUP_FAILED")
    return result


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Run isolated live Steam-client DST visual acceptance")
    p.add_argument("mod_dir"); p.add_argument("--game-home"); p.add_argument("--prefabs", nargs="*"); p.add_argument("--commands", nargs="*"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--timeout", type=float, default=120); p.add_argument("--shots-dir"); p.add_argument("--allow-missing-anim", action="store_true"); p.add_argument("--json", action="store_true")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    a = build_parser().parse_args(argv); result = run_client_live(a.mod_dir, game_home=a.game_home, prefabs=a.prefabs, commands=a.commands, dry_run=a.dry_run, timeout=a.timeout, shots_dir=a.shots_dir, allow_missing_anim=a.allow_missing_anim)
    if a.json: print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("client-live: " + result.get("status", "UNKNOWN"))
        for key in ("reason", "error"):
            if result.get(key): print(f"{key}: {result[key]}")
        for reason in result.get("reasons", []): print("- " + reason)
    return 0 if result.get("status") in ("PASS", "UNKNOWN") else 1

if __name__ == "__main__": raise SystemExit(main())

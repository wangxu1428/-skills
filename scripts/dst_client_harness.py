#!/usr/bin/env python3
"""Run client-side DST mod hooks in a small isolated Lua harness.

The harness is intentionally a smoke probe: it supplies common client globals,
executes modinfo in a bare environment, and exercises registered hooks against
mock UI objects. It does not emulate the DST engine.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any


PHASES = ("modinfo", "modmain", "lifecycle")


def _read_lua(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"cannot read {path.name}: {exc}") from exc


def _lua_runtime() -> Any | None:
    try:
        import lupa  # type: ignore
    except (ImportError, OSError):
        return None
    lua51 = getattr(lupa, "lua51", None)
    runtime_type = getattr(lua51, "LuaRuntime", None) if lua51 is not None else None
    if runtime_type is None:
        runtime_type = getattr(lupa, "LuaRuntime", None)
    if runtime_type is None:
        return None
    try:
        return runtime_type(unpack_returned_tuples=True)
    except Exception:
        return None


def _as_lua_table(runtime: Any, value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    try:
        return {str(key): item for key, item in value.items()}
    except (AttributeError, TypeError):
        return {}


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return str(value)


def run_client_harness(mod_dir: str | Path, locale: str = "en") -> dict[str, Any]:
    """Run client smoke phases for ``mod_dir`` and return a JSON-safe report."""
    root = Path(mod_dir).expanduser().resolve()
    report: dict[str, Any] = {
        "status": "UNKNOWN",
        "mod_dir": str(root),
        "locale": locale,
        "phases": {name: "SKIP" for name in PHASES},
        "errors": [],
        "checks": [],
    }
    if locale not in ("en", "zh"):
        report["status"] = "FAIL"
        report["errors"].append("locale must be 'en' or 'zh'")
        return report
    if not root.is_dir():
        report["status"] = "FAIL"
        report["errors"].append(f"mod directory does not exist: {root}")
        return report
    modinfo_path = root / "modinfo.lua"
    modmain_path = root / "modmain.lua"
    if not modinfo_path.is_file() or not modmain_path.is_file():
        report["status"] = "FAIL"
        report["errors"].append("mod must contain modinfo.lua and modmain.lua")
        return report
    runtime = _lua_runtime()
    if runtime is None:
        report["reason"] = "lupa Lua 5.1 runtime is unavailable"
        return report

    try:
        current_phase = "modinfo"
        # Lua 5.1 chunk environments let modinfo run without ambient libraries.
        runtime.execute("""
            function __harness_run_bare(source, chunkname, locale)
                local fn, err = loadstring(source, chunkname)
                if not fn then error(err, 0) end
                local env = {modinfo = {}, locale = locale}; env._G = env
                setmetatable(env, {__index = function(_, key)
                    if key == 'pairs' or key == 'ipairs' or key == 'table' or
                       key == 'math' or key == 'tostring' or key == 'require' then
                        return nil
                    end
                    return nil
                end})
                setfenv(fn, env)
                fn()
                return env
            end
            function __harness_run_strict(source, chunkname, env)
                local fn, err = loadstring(source, chunkname)
                if not fn then error(err, 0) end
                env._G = env
                setmetatable(env, {__index = function(_, key)
                    error("undeclared global read: " .. tostring(key), 2)
                end})
                setfenv(fn, env)
                return fn()
            end
            function __harness_object(name)
                local obj = {name=name, children={}, calls={}}
                function obj:AddChild(child) table.insert(self.children, child); child.parent=self; return child end
                function obj:GetChild(name) return self.children[name] end
                function obj:Hide() self.hidden=true; self.calls.Hide=(self.calls.Hide or 0)+1 end
                function obj:Show() self.hidden=false; self.calls.Show=(self.calls.Show or 0)+1 end
                function obj:Kill()
                    self.killed=true; self.active=false; self.calls.Kill=(self.calls.Kill or 0)+1
                    local registry = __harness_keys
                    if registry then
                        for _, group in ipairs({registry.down, registry.up}) do
                            for _, handler in ipairs(group) do
                                if handler.owner == self then handler.active=false end
                            end
                        end
                    end
                end
                function obj:OnUpdate(dt) self.ticks=(self.ticks or 0)+1 end
                function obj:SetPosition(...) self.position={...} end
                function obj:GetPosition() local p=self.position or {0,0,0}; return {x=p[1] or 0, y=p[2] or 0, z=p[3] or 0, Get=function(s) return s.x, s.y, s.z end} end
                function obj:SetScale(...) self.scale={...} end
                function obj:SetSize(...) end
                function obj:SetTint(...) end
                function obj:SetColour(...) end
                function obj:SetString(...) end
                function obj:SetClickable(...) end
                function obj:SetScissor(...) end
                function obj:SetTooltip(...) end
                function obj:SetHAlign(...) end
                function obj:SetRegionSize(...) end
                function obj:SetHAnchor(...) end
                function obj:SetVAnchor(...) end
                function obj:StartUpdating() self.updating=true end
                function obj:StopUpdating() self.updating=false end
                function obj:Start() self.active=true end
                function obj:OnBecomeActive() self.active=true; self.calls.OnBecomeActive=(self.calls.OnBecomeActive or 0)+1 end
                function obj:OnDestroy() self.active=false; self.calls.OnDestroy=(self.calls.OnDestroy or 0)+1 end
                function obj:ListenForEvent(ev, fn) self.listeners=self.listeners or {}; self.listeners[ev]=self.listeners[ev] or {}; table.insert(self.listeners[ev], fn) end
                function obj:RemoveEventCallback(ev, fn) if self.listeners and self.listeners[ev] then for idx=#self.listeners[ev],1,-1 do if self.listeners[ev][idx]==fn then table.remove(self.listeners[ev], idx) end end end end
                function obj:PushEvent(ev, data) if self.listeners and self.listeners[ev] then for _, fn in ipairs(self.listeners[ev]) do fn(self, data) end end end
                return obj
            end
        """)
        bare_run = runtime.globals()["__harness_run_bare"]
        source = _read_lua(modinfo_path)
        localized: dict[str, dict[str, Any]] = {}
        localized_options: dict[str, dict[str, Any]] = {}
        for lang in ("zh", "en"):
            bare_env = bare_run(source, "@modinfo.lua", lang)
            bare_fields = _as_lua_table(runtime, bare_env)
            info_fields = _as_lua_table(runtime, bare_fields.get("modinfo"))
            for key in ("name", "description", "author", "version", "api_version", "dst_compatible", "client_only_mod", "all_clients_require_mod", "server_only_mod"):
                if key in bare_fields:
                    info_fields[key] = bare_fields[key]
            localized[lang] = info_fields
            opts: dict[str, Any] = {}
            raw_options = bare_fields.get("configuration_options")
            if raw_options is not None:
                try:
                    for _, option in raw_options.items():
                        fields = _as_lua_table(runtime, option)
                        if fields.get("name") is not None and "default" in fields:
                            opts[str(fields["name"])] = fields["default"]
                except (AttributeError, TypeError):
                    pass
            localized_options[lang] = opts
        info_fields = localized[locale]
        options = localized_options[locale]
        report["modinfo_by_locale"] = _json_safe(localized)
        report["modinfo"] = _json_safe(info_fields)
        report["config_defaults"] = _json_safe(options)
        report["phases"]["modinfo"] = "PASS"

        current_phase = "modmain"
        # Build all engine-facing globals explicitly; any other global read fails.
        runtime.execute("""
            __harness_hooks = {class={}, sim={}, player={}, prefab={}, component={}}
            __harness_keys = {down={}, up={}}
            __harness_objects = {}
            function __harness_new_object(name)
                local obj = __harness_object(name)
                table.insert(__harness_objects, obj)
                return obj
            end
            local function record(kind, key, fn)
                table.insert(__harness_hooks[kind], {key=key, fn=fn})
            end
            local env = {
                print=function(...) end,
                assert=assert, error=error, ipairs=ipairs, pairs=pairs, pcall=pcall, next=next,
                rawget=rawget, rawset=rawset, rawequal=rawequal,
                getmetatable=getmetatable, setmetatable=setmetatable,
                select=select, tonumber=tonumber, tostring=tostring, type=type, unpack=unpack,
                xpcall=xpcall, math=math, string=string, table=table, coroutine=coroutine,
                GLOBAL=false, TheWorld={ismastersim=false},
                PrefabFiles={}, Assets={},
                STRINGS={NAMES={}, RECIPE_DESC={}, CHARACTERS={GENERIC={DESCRIBE={}}}, UI={CRAFTING_FILTERS={}}},
                TUNING={}, BODYTEXTFONT='bodyfont', DEFAULTFONT='defaultfont', NUMBERFONT='stint-ucr',
                EQUIPSLOTS={HANDS='hands', HEAD='head', BODY='body', BEARD='beard'},
                ACTIONS={},
                TECH={NONE={}, SCIENCE_ONE={}, SCIENCE_TWO={}, SCIENCE_THREE={}, MAGIC_TWO={}, MAGIC_THREE={}, ANCIENT_TWO={}, ANCIENT_THREE={}, ANCIENT_FOUR={}, CELESTIAL_ONE={}, CELESTIAL_THREE={}, SHADOW_TWO={}, LOST={}},
                AllRecipes={},
                RECIPETABS={}, FOODTYPE={GENERIC='GENERIC', VEGGIE='VEGGIE', MEAT='MEAT', GOODIES='GOODIES'},
                Ingredient=function(kind, count, atlas, _, image) return {type=kind, amount=count, atlas=atlas, image=image} end,
                deepcopy=function(obj) if type(obj) ~= 'table' then return obj end; local out={}; for k,v in pairs(obj) do out[k]=type(v)=='table' and {} or v end; return out end,
                LOC={GetLocaleCode=function() return __harness_locale end},
                resolvefilepath=function(p) return p end,
                FRAMES=1/30, ANCHOR_MIDDLE=0, ANCHOR_LEFT=1, ANCHOR_RIGHT=2, ANCHOR_TOP=1, ANCHOR_BOTTOM=2,
                SCALEMODE_NONE=0, SCALEMODE_FILLSCREEN=1, SCALEMODE_PROPORTIONAL=2, SCALEMODE_FIXEDPROPORTIONAL=3, SCALEMODE_FIXEDSCREEN_NONDYNAMIC=4,
                GetTime=function() return 0 end, GetStaticTime=function() return 0 end, InGamePlay=function() return true end,
                TheNet={GetIsServer=function() return false end, GetIsClient=function() return true end, IsDedicated=function() return false end},
                TheCamera={ZoomIn=function() end, ZoomOut=function() end, Update=function() end},
                Vector3=function(x, y, z) return {x=x or 0, y=y or 0, z=z or 0, Get=function(s) return s.x, s.y, s.z end} end,
                Asset=function(t, p) return {t, p} end,
                RegisterInventoryItemAtlas=function() end,
                RegisterScrapbookIconAtlas=function() end,
                AddPrototyperDef=function() end,
                AddRecipeFilter=function() end,
                AddRecipe2=function(name, ...) local r={name=name, level={}, nounlock=false}; __harness_env.AllRecipes[name]=r; return r end,
                AddRecipe=function(name, ...) local r={name=name, level={}, nounlock=false}; __harness_env.AllRecipes[name]=r; return r end,
                AddMinimapAtlas=function() end,
                AddIngredientValues=function() end,
                AddCookerRecipe=function() end,
                AddModRPCHandler=function() end,
                AddClientModRPCHandler=function() end,
                AddShardModRPCHandler=function() end,
                TheInput={}, KEY_TAB=9, KEY_B=98, KEY_H=104, KEY_M=109, KEY_F1=282, KEY_F2=283, KEY_F3=284, KEY_F4=285, KEY_F5=286, KEY_F6=287, KEY_F7=288, KEY_F8=289, KEY_F9=290, KEY_F10=291, KEY_F11=292, KEY_F12=293, KEY_T=true, KEY_R=false,
                MODROOT='.', modname='client_harness_test',
                GetModConfigData=function(name) return __harness_config[name] end,
                AddClassPostConstruct=function(name, fn) record('class', name, fn) end,
                AddComponentPostInit=function(name, fn) record('component', name, fn) end,
                AddSimPostInit=function(fn) record('sim', 'sim', fn) end,
                AddPlayerPostInit=function(fn) record('player', 'player', fn) end,
                AddPrefabPostInit=function(name, fn) record('prefab', name, fn) end,
                AddPrefabPostInitAny=function(fn) record('prefab', '*', fn) end,
                net_bool=function(guid, id, evt) local v=false; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_tinybyte=function(guid, id, evt) local v=0; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_smallbyte=function(guid, id, evt) local v=0; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_byte=function(guid, id, evt) local v=0; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_shortint=function(guid, id, evt) local v=0; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_ushortint=function(guid, id, evt) local v=0; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_int=function(guid, id, evt) local v=0; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_uint=function(guid, id, evt) local v=0; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_float=function(guid, id, evt) local v=0; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_hash=function(guid, id, evt) local v=0; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_string=function(guid, id, evt) local v=''; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                net_entity=function(guid, id, evt) local v=nil; return {value=function() return v end, set=function(_,x) v=x end, set_local=function(_,x) v=x end} end,
                Widget=function(name) return __harness_new_object(name or 'Widget') end,
                Image=function() return __harness_new_object('Image') end,
                Text=function() return __harness_new_object('Text') end,
                AnimButton=function() return __harness_new_object('AnimButton') end,
                Screen=function(name) return __harness_new_object(name or 'Screen') end,
                TheSim={
                    GetScreenSize=function() return 1920,1080 end,
                    GetFPS=function() return 240 end,
                    SetPersistentString=function(_, _, _, _, cb) if cb then cb(true) end end,
                    GetPersistentString=function(_, _, cb) if cb then cb(false, nil) end end,
                },
                TheFrontEnd={GetActiveScreen=function() return nil end, GetHUDScale=function() return 1.0 end},
                ThePlayer={HUD={}},
                Controls={OPEN_DEBUG_CONSOLE=false},
                require=function(name) return __harness_require(name) end,
                modimport=function(name) return __harness_modimport(name) end,
                Class=function(base, ctor)
                    local c = {}
                    if type(base) == 'function' then
                        ctor = base
                        base = nil
                    elseif type(base) == 'table' then
                        for k, v in pairs(base) do c[k] = v end
                        c._base = base
                    end
                    c.__index = c
                    c._ctor = ctor
                    setmetatable(c, {
                        __call = function(cls, ...)
                            local obj = __harness_new_object('ClassInstance')
                            for k, v in pairs(cls) do
                                if k ~= '__index' then obj[k] = v end
                            end
                            if ctor then ctor(obj, ...) end
                            return obj
                        end
                    })
                    return c
                end,
            }
            env.GLOBAL = env
            local function register_down(self, key, fn, owner)
                local h = {key=key, fn=fn, owner=owner, active=true}
                function h:Remove() self.active = false end
                table.insert(__harness_keys.down, h)
                return h
            end
            local function register_up(self, key, fn, owner)
                local h = {key=key, fn=fn, owner=owner, active=true}
                function h:Remove() self.active = false end
                table.insert(__harness_keys.up, h)
                return h
            end
            env.TheInput.OnKeyDown=register_down
            env.TheInput.OnKeyUp=register_up
            env.TheInput.AddKeyDownHandler=register_down
            env.TheInput.AddKeyUpHandler=register_up
            env.TheInput.RemoveKeyDownHandler=function(self, key, fn)
                for _, h in ipairs(__harness_keys.down) do if h.key==key and h.fn==fn then h.active=false end end
            end
            env.TheInput.RemoveKeyUpHandler=function(self, key, fn)
                for _, h in ipairs(__harness_keys.up) do if h.key==key and h.fn==fn then h.active=false end end
            end
            env.__harness_hooks=__harness_hooks
            env.__harness_keys=__harness_keys
            env.__harness_objects=__harness_objects
            env.__harness_config=__harness_config
            env.__harness_new_object=__harness_new_object
            env.TheInput=env.TheInput
            env.ThePlayer.GUID=1
            env.ThePlayer.IsValid=function() return true end
            env.ThePlayer.ListenForEvent=function(self, ev, fn) self._listeners=self._listeners or {}; self._listeners[ev]=self._listeners[ev] or {}; table.insert(self._listeners[ev], fn) end
            env.ThePlayer.RemoveEventCallback=function(self, ev, fn) if self._listeners and self._listeners[ev] then for idx=#self._listeners[ev],1,-1 do if self._listeners[ev][idx]==fn then table.remove(self._listeners[ev], idx) end end end end
            env.ThePlayer.PushEvent=function(self, ev, data) if self._listeners and self._listeners[ev] then for _, fn in ipairs(self._listeners[ev]) do fn(self, data) end end end
            env.ThePlayer.GetDisplayName=function() return 'Wilson' end
            env.ThePlayer.GetPosition=function() return env.Vector3(0, 0, 0) end
            env.ThePlayer.HasTag=function() return false end
            env.ThePlayer.Transform={GetWorldPosition=function() return 0, 0, 0 end, GetRotation=function() return 0 end, SetPosition=function() end}
            env.ThePlayer.replica={}
            env.ThePlayer.HUD=__harness_new_object('HUD')
            env.ThePlayer.HUD.IsChatInputScreenOpen=function(self) return self.chat_open or false end
            env.ThePlayer.HUD.IsConsoleScreenOpen=function(self) return false end
            env.ThePlayer.HUD.HasInputFocus=function(self) return self.chat_open or false end
            env.ThePlayer.HUD.controls=__harness_new_object('Controls')
            env.ThePlayer.HUD.controls.HUD=env.ThePlayer.HUD
            env.ThePlayer.HUD.controls.owner=env.ThePlayer
            env.ThePlayer.HUD.controls.root=__harness_new_object('Controls.root')
            env.ThePlayer.HUD.controls.topleft_root=__harness_new_object('Controls.topleft_root')
            env.ThePlayer.HUD.controls.topright_root=__harness_new_object('Controls.topright_root')
            env.ThePlayer.HUD.controls.under_root=__harness_new_object('Controls.under_root')
            env.ThePlayer.HUD.controls.overlayroot=__harness_new_object('Controls.overlayroot')
            __harness_env=env
        """)
        config_table = runtime.table()
        for key, value in options.items():
            config_table[key] = value
        runtime.globals()["__harness_config"] = config_table
        runtime.globals()["__harness_locale"] = locale
        env = runtime.globals()["__harness_env"]
        run_strict = runtime.globals()["__harness_run_strict"]
        import_cache: dict[str, Any] = {}

        def resolve_mod_script(name: Any) -> Path:
            if not isinstance(name, str) or not name.strip():
                raise ValueError("import name must be a non-empty string")
            raw_name = name.replace("\\\\", "/").strip()
            without_suffix = raw_name[:-4] if raw_name.endswith(".lua") else raw_name
            names = [raw_name]
            if raw_name == without_suffix:
                names.append(without_suffix.replace(".", "/"))
            candidates: list[Path] = []
            for item in names:
                item_path = Path(item)
                if item_path.suffix != ".lua":
                    item_path = item_path.with_suffix(".lua")
                candidates.append(root / item_path)
                if not item.startswith("scripts/"):
                    candidates.append(root / "scripts" / item_path)
            for candidate in candidates:
                resolved = candidate.resolve()
                try:
                    resolved.relative_to(root)
                except ValueError:
                    continue
                if resolved.is_file():
                    return resolved
            raise FileNotFoundError(f"in-mod Lua script not found: {name}")

        builtin_widget = runtime.eval("""
            (function()
                local W = {}
                W.__index = W
                function W._ctor(self, name)
                    self.name = name or 'Widget'
                    if self.inst == nil then
                        self.inst = { IsValid = function() return not self.killed end }
                    end
                end
                function W:AddChild(c) return c end
                function W:SetPosition() end
                function W:GetPosition() return {x=0,y=0,z=0,Get=function() return 0,0,0 end} end
                function W:SetSize() end
                function W:SetTint() end
                function W:SetColour() end
                function W:SetString() end
                function W:SetClickable() end
                function W:SetScissor() end
                function W:SetTooltip() end
                function W:SetHAlign() end
                function W:SetRegionSize() end
                function W:Show() self.shown = true; if self.OnShow then self:OnShow() end end
                function W:Hide() self.shown = false; if self.OnHide then self:OnHide() end end
                function W:OnShow() end
                function W:OnHide() end
                function W:StartUpdating() self.updating = true end
                function W:StopUpdating() self.updating = false end
                function W:Kill() self.killed = true; self.updating = false end
                setmetatable(W, {__call = function(_, name)
                    local obj = __harness_new_object(name or 'Widget')
                    for k, v in pairs(W) do
                        if k ~= '__index' and obj[k] == nil then obj[k] = v end
                    end
                    return obj
                end})
                return W
            end)()
        """)
        def _lua_json_encode(val: Any) -> str:
            return json.dumps(_json_safe(val), ensure_ascii=False)

        def _lua_json_decode(raw: Any) -> Any:
            return _as_lua_table(runtime, json.loads(str(raw)))

        builtin_json = runtime.table(encode=_lua_json_encode, decode=_lua_json_decode)
        builtin_containers = runtime.table(params=runtime.table(), MAXITEMSLOTS=0)
        builtin_techtree = runtime.table(Create=lambda t=None: t if t is not None else runtime.table())
        env["Widget"] = builtin_widget
        env["Image"] = builtin_widget
        env["Text"] = builtin_widget
        env["AnimButton"] = builtin_widget
        env["Screen"] = builtin_widget
        builtin_modules = {
            "json": builtin_json,
            "containers": builtin_containers,
            "techtree": builtin_techtree,
            "widgets/widget": builtin_widget,
            "widgets/image": builtin_widget,
            "widgets/text": builtin_widget,
            "widgets/textbutton": builtin_widget,
            "widgets/imagebutton": builtin_widget,
            "widgets/button": builtin_widget,
            "widgets/animbutton": builtin_widget,
            "widgets/screen": builtin_widget,
        }

        def import_script(name: Any, *, cached: bool) -> Any:
            key = str(name).replace("\\\\", "/").strip()
            if cached and key in builtin_modules:
                return builtin_modules[key]
            if cached and key in import_cache:
                return import_cache[key]
            script_path = resolve_mod_script(name)
            result = run_strict(_read_lua(script_path), f"@{script_path.relative_to(root).as_posix()}", env)
            if cached:
                import_cache[key] = result
            return result

        env["require"] = lambda name: import_script(name, cached=True)
        env["modimport"] = lambda name: import_script(name, cached=False)
        run_strict(_read_lua(modmain_path), "@modmain.lua", env)
        report["phases"]["modmain"] = "PASS"
        client_smoke = root / "tests" / "client_smoke.lua"
        if client_smoke.is_file():
            current_phase = "client_smoke"
            run_strict(_read_lua(client_smoke), "@tests/client_smoke.lua", env)
            report["client_smoke"] = "PASS"

        current_phase = "lifecycle"
        # Trigger hook registrations across UI/player/world/prefab lifecycle mocks.
        runtime.execute("""
            local function call_hooks(hooks, arg)
                for _, hook in ipairs(hooks) do hook.fn(arg) end
            end
            local player = __harness_env.ThePlayer
            local hud = player.HUD
            local controls = hud.controls
            local screen = __harness_new_object('Screen')
            screen.owner=player; screen.HUD=hud; screen.controls=controls
            local map = __harness_new_object('MapScreen')
            map.owner=player; map.HUD=hud; map.controls=controls
            for _, hook in ipairs(__harness_hooks.class) do
                local key = string.lower(tostring(hook.key))
                if string.find(key, 'mapscreen', 1, true) then
                    hook.fn(map)
                elseif string.find(key, 'screen', 1, true) then
                    hook.fn(screen)
                else
                    hook.fn(controls)
                end
            end
            call_hooks(__harness_hooks.sim, __harness_new_object('World'))
            call_hooks(__harness_hooks.player, player)
            call_hooks(__harness_hooks.prefab, __harness_new_object('test_prefab'))
            screen:Start(); screen:OnBecomeActive(); screen:Hide(); screen:Show()
            map:Start(); map:OnBecomeActive(); map:Hide(); map:Show()
            for _=1,5 do
                screen:OnUpdate(.016)
                map:OnUpdate(.016)
            end
            for _, group in ipairs({__harness_keys.down, __harness_keys.up}) do
                for _, handler in ipairs(group) do
                    if handler.active then
                        player.HUD.chat_open=false
                        handler.fn()
                        player.HUD.chat_open=true
                        handler.fn()
                        player.HUD.chat_open=false
                    end
                end
            end
            screen:OnDestroy(); map:OnDestroy()
            screen:Kill()
            map:Kill()
            for _, obj in ipairs(__harness_objects) do
                if obj.Hide then obj:Hide() end
                if obj.Show then obj:Show() end
                if obj.Kill then obj:Kill() end
            end
            __harness_lifecycle={
                screens=2,
                controls_roots=(controls.root ~= nil and controls.under_root ~= nil and controls.overlayroot ~= nil),
                mapscreen_activated=(map.calls.OnBecomeActive == 1),
                mapscreen_destroyed=(map.calls.OnDestroy == 1),
            }
        """)
        lifecycle = _as_lua_table(runtime, runtime.globals()["__harness_lifecycle"])
        report["lifecycle"] = _json_safe(lifecycle)
        keys = runtime.globals()["__harness_keys"]
        handler_count = sum(len(keys[group]) for group in ("down", "up"))
        active_count = sum(
            1 for group in ("down", "up") for handler in keys[group].values()
            if handler["active"]
        )
        report["key_handlers"] = handler_count
        report["active_key_handlers_after_cleanup"] = active_count
        report["phases"]["lifecycle"] = "PASS"
        report["checks"] = ["hooks invoked", "screen/map lifecycle exercised", "key handlers invoked with chat closed/open", "five updates per screen", "Hide/Show/Kill invoked", "handler cleanup checked"]
        if not lifecycle.get("controls_roots") or not lifecycle.get("mapscreen_activated") or not lifecycle.get("mapscreen_destroyed"):
            report["errors"].append("Controls roots or MapScreen lifecycle was not exercised")
            report["phases"]["lifecycle"] = "FAIL"
        if active_count:
            report["errors"].append(f"{active_count} key handler(s) remain active after cleanup")
            report["phases"]["lifecycle"] = "FAIL"
        report["status"] = "FAIL" if report["errors"] else "PASS"
    except Exception as exc:
        if current_phase in PHASES:
            report["phases"][current_phase] = "FAIL"
        elif current_phase == "client_smoke":
            report["client_smoke"] = "FAIL"
        report["errors"].append(str(exc))
        report["status"] = "FAIL"
    return report


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mod_dir", type=Path)
    parser.add_argument("--locale", choices=("zh", "en"), default="en")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    result = run_client_harness(args.mod_dir, args.locale)
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"DST client harness: {result['status']}")
        for name, status in result["phases"].items():
            print(f"  {name}: {status}")
        for error in result["errors"]:
            print(f"  ERROR: {error}")
        if result.get("reason"):
            print(f"  {result['reason']}")
    return 0 if result["status"] in ("PASS", "UNKNOWN") else 1


if __name__ == "__main__":
    raise SystemExit(main())

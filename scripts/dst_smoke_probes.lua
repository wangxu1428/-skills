-- Isolated DST smoke probes. This mod only spawns and exercises mod-owned prefabs
-- through public vanilla APIs; it does not alter game files or ownership state.
local CONFIG = TUNING ~= nil and TUNING.__DST_QA_SMOKE_CONFIG or nil
if type(CONFIG) ~= "table" and GLOBAL ~= nil then
    CONFIG = GLOBAL.rawget(GLOBAL, "__DST_QA_SMOKE_CONFIG")
end
CONFIG = type(CONFIG) == "table" and CONFIG or {}
local SpawnPrefab = GLOBAL.SpawnPrefab
local CreateEntity = GLOBAL.CreateEntity
local SpawnSaveRecord = GLOBAL.rawget(GLOBAL, "SpawnSaveRecord")
local assert = GLOBAL.assert
local ipairs = GLOBAL.ipairs
local pairs = GLOBAL.pairs
local type = GLOBAL.type
local tostring = GLOBAL.tostring
local print = GLOBAL.print
local xpcall = GLOBAL.xpcall
local select = GLOBAL.select
local table = GLOBAL.table
local string = GLOBAL.string

local step_failed = false

local function log_step(name, ok, detail)
    if not ok then step_failed = true end
    print("[DST_SMOKE_STEP] " .. tostring(name) .. "=" .. (ok and "PASS" or "FAIL") .. (detail and (" " .. tostring(detail)) or ""))
end

local function valid(inst)
    return inst ~= nil and inst.IsValid ~= nil and inst:IsValid()
end

local function traceback(err)
    local dbg = GLOBAL.rawget(GLOBAL, "debug")
    return dbg ~= nil and dbg.traceback ~= nil and dbg.traceback(tostring(err)) or tostring(err)
end

local function safely(step, fn)
    local ok, result = GLOBAL.xpcall(fn, traceback)
    log_step(step, ok, ok and nil or result)
    return ok, result
end

local function prefab_list()
    local result = {}
    for _, name in ipairs(CONFIG.prefabs or {}) do
        if type(name) == "string" and name ~= "" then
            table.insert(result, name)
        end
    end
    return result
end

local function make_actor()
    local actor = SpawnPrefab("wilson") or SpawnPrefab("pigman")
    if valid(actor) then
        return actor
    end
    local entity = CreateEntity()
    entity.entity:AddTransform()
    entity:AddTag("player")
    return entity
end

local function make_inanimate_target()
    local target = CreateEntity()
    target.entity:AddTransform()
    target:AddTag("structure")
    return target
end

local function run_probe(prefab, modes)
    local inst
    local spawn_ok = safely("spawn:" .. prefab, function()
        inst = SpawnPrefab(prefab)
        assert(valid(inst), "SpawnPrefab returned no valid entity: " .. prefab)
    end)
    if not spawn_ok then return end
    if valid(inst) then inst:Remove() end

    local ordered_modes = {}
    for _, mode in ipairs(modes) do
        if mode ~= "cleanup_and_delayed" then table.insert(ordered_modes, mode) end
    end
    for _, mode in ipairs(modes) do
        if mode == "cleanup_and_delayed" then table.insert(ordered_modes, mode) end
    end
    local function fresh_instance()
        inst = SpawnPrefab(prefab)
        assert(valid(inst), "could not respawn probe prefab: " .. prefab)
    end
    for _, mode in ipairs(ordered_modes) do
        if mode == "equip_or_use" then
            safely("equip_or_use:" .. prefab, function()
                fresh_instance()
                local actor = make_actor()
                assert(valid(actor), "could not create test actor")
                if inst.components and inst.components.equippable and actor.components and actor.components.inventory then
                    actor.components.inventory:Equip(inst)
                elseif inst.components and inst.components.edible and actor.components and actor.components.eater then
                    actor.components.eater:Eat(inst)
                elseif inst.components and inst.components.deployable then
                    inst.components.deployable:Deploy(actor:GetPosition(), actor)
                elseif inst.components and inst.components.workable then
                    inst.components.workable:Destroy(actor)
                elseif inst.components and inst.components.follower then
                    inst.components.follower:SetLeader(actor)
                elseif inst.components and inst.components.debuff then
                    actor:AddDebuff(prefab, prefab)
                elseif inst.components and inst.components.timer then
                    inst.components.timer:StartTimer("dst_smoke", 0.1)
                elseif inst.components and inst.components.health then
                    assert(inst.components.health.currenthealth ~= nil, "tweak health field missing")
                else
                    assert(valid(inst), "generic prefab became invalid")
                end
                if valid(actor) then actor:Remove() end
            end)
        elseif mode == "attack_living" or mode == "attack_inanimate" then
            safely(mode .. ":" .. prefab, function()
                fresh_instance()
                local target
                if mode == "attack_living" then
                    target = SpawnPrefab("pigman") or SpawnPrefab("beefalo")
                    assert(valid(target), "could not create living attack target")
                    assert(target.components and target.components.health and target.components.freezable, "living target missing health/freezable")
                else
                    target = make_inanimate_target()
                    assert(valid(target), "could not create inanimate attack target")
                    assert(not (target.components and target.components.health), "inanimate target unexpectedly has health")
                    assert(not (target.components and target.components.freezable), "inanimate target unexpectedly has freezable")
                end
                if inst.components and inst.components.weapon then
                    local attacker = make_actor()
                    inst.components.weapon:OnAttack(target, attacker)
                    if valid(attacker) then attacker:Remove() end
                end
                if valid(target) then target:Remove() end
            end)
        elseif mode == "save_load" then
            safely("save_load:" .. prefab, function()
                fresh_instance()
                assert(inst.GetSaveRecord ~= nil, "GetSaveRecord unavailable")
                local record = inst:GetSaveRecord()
                if record ~= nil and SpawnSaveRecord ~= nil then
                    local restored = SpawnSaveRecord(record, {})
                    if valid(restored) then restored:Remove() end
                end
            end)
        elseif mode == "cleanup_and_delayed" then
            safely("cleanup_and_delayed:" .. prefab, function()
                fresh_instance()
                inst:DoTaskInTime(0, function(entity)
                    if valid(entity) then entity:Remove() end
                end)
                inst:Remove()
                GLOBAL.TheWorld:DoTaskInTime(0.2, function() end)
            end)
        elseif mode == "tweak" then
            safely("tweak:" .. prefab, function()
                fresh_instance()
                assert(valid(inst), "tweak target invalid")
                if inst.components and inst.components.weapon then
                    assert(type(inst.components.weapon.damage) == "number", "weapon damage is not numeric")
                elseif inst.components and inst.components.armor then
                    assert(type(inst.components.armor.absorption) == "number", "armor absorption is not numeric")
                elseif inst.components and inst.components.edible then
                    assert(type(inst.components.edible.healthvalue) == "number", "food health value is not numeric")
                else
                    assert(inst.prefab == prefab, "generic prefab identity changed")
                end
            end)
        end
        if valid(inst) then inst:Remove() end
    end

    if valid(inst) then inst:Remove() end
end

local function run_all()
    step_failed = false
    local prefabs = prefab_list()
    local modes = CONFIG.probes or { "equip_or_use", "attack_living", "attack_inanimate", "save_load", "cleanup_and_delayed", "tweak" }
    if #prefabs == 0 then
        safely("generic_fallback", function() assert(SpawnPrefab("rock1") ~= nil, "generic fallback unavailable") end)
        GLOBAL.TheWorld:DoTaskInTime(0.3, function()
            if step_failed then print("[DST_SMOKE_FAIL] generic fallback failed") else print("[DST_SMOKE_PASS]") end
        end)
        return
    end
    for _, prefab in ipairs(prefabs) do
        safely("prefab:" .. prefab, function() run_probe(prefab, modes) end)
    end
    GLOBAL.TheWorld:DoTaskInTime(0.3, function()
        if step_failed then
            print("[DST_SMOKE_FAIL] one or more smoke probe steps failed")
        else
            print("[DST_SMOKE_PASS]")
        end
    end)
end

local probe_started = false
AddSimPostInit(function()
    if probe_started then return end
    probe_started = true
    GLOBAL.TheWorld:DoTaskInTime(1, function()
        local ok, err = GLOBAL.xpcall(run_all, traceback)
        if not ok then print("[DST_SMOKE_FAIL] " .. tostring(err)) end
    end)
end)

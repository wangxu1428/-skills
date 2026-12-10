-- Server timed-buff helper + remaining-seconds netvar (net_ushortint).
-- AttachNetvar must run on BOTH client and server (player post-init).
-- Apply/Clear are server-authoritative; buffs are intentionally not persisted.
local BuffHud = {}

local FIELD = "_{{mod_id}}_buff_secs"
local NETVAR_ID = "{{mod_id}}_buff_secs"
local MAX_SECS = 65535

BuffHud.DIRTY_EVENT = "{{mod_id}}_buff_dirty"

-- Weak keys so removed entities never leak state.
local states = setmetatable({}, { __mode = "k" })

function BuffHud.AttachNetvar(inst)
    if inst ~= nil and inst[FIELD] == nil then
        inst[FIELD] = net_ushortint(inst.GUID, NETVAR_ID, BuffHud.DIRTY_EVENT)
    end
end

function BuffHud.GetRemaining(inst)
    local netvar = inst ~= nil and inst[FIELD] or nil
    return netvar ~= nil and netvar:value() or 0
end

local function Publish(inst, state)
    if not inst:IsValid() then
        return
    end
    local now = GetTime()
    local secs = 0
    for _, buff in pairs(state.buffs) do
        local left = math.ceil(buff.expires - now)
        if left > secs then
            secs = left
        end
    end
    local netvar = inst[FIELD]
    if netvar ~= nil then
        netvar:set(math.max(0, math.min(MAX_SECS, secs)))
    end
end

local function StopBuff(inst, state, name)
    local buff = state.buffs[name]
    if buff == nil then
        return
    end
    state.buffs[name] = nil
    if buff.prefab ~= nil and inst:IsValid() and inst.components.debuffable ~= nil then
        inst.components.debuffable:RemoveDebuff(name)
    end
    if buff.onstop ~= nil then
        buff.onstop(inst, name)
    end
end

local function CancelTick(state)
    if state.task ~= nil then
        state.task:Cancel()
        state.task = nil
    end
end

function BuffHud.ClearAll(inst)
    local state = states[inst]
    if state == nil then
        return
    end
    states[inst] = nil
    CancelTick(state)
    inst:RemoveEventCallback("onremove", state.onclear)
    inst:RemoveEventCallback("death", state.onclear)
    for name in pairs(state.buffs) do
        StopBuff(inst, state, name)
    end
    Publish(inst, state)
end

local function Tick(inst)
    local state = states[inst]
    if state == nil then
        return
    end
    local now = GetTime()
    local expired = {}
    for name, buff in pairs(state.buffs) do
        if buff.expires <= now then
            expired[#expired + 1] = name
        end
    end
    for _, name in ipairs(expired) do
        StopBuff(inst, state, name)
    end
    Publish(inst, state)
    if next(state.buffs) == nil then
        CancelTick(state)
    end
end

-- opts: { prefab = "debuff prefab for components.debuffable", onstart = fn(inst, name), onstop = fn(inst, name) }
function BuffHud.Apply(inst, name, duration, opts)
    if TheWorld == nil or not TheWorld.ismastersim then
        return false
    end
    if inst == nil or not inst:IsValid() or type(name) ~= "string" then
        return false
    end
    if type(duration) ~= "number" or duration ~= duration or duration <= 0 then
        return false
    end
    opts = opts or {}

    local state = states[inst]
    if state == nil then
        state = { buffs = {} }
        state.onclear = function()
            BuffHud.ClearAll(inst)
        end
        states[inst] = state
        inst:ListenForEvent("onremove", state.onclear)
        inst:ListenForEvent("death", state.onclear)
    end

    local buff = state.buffs[name]
    if buff ~= nil then
        buff.expires = GetTime() + duration
    else
        state.buffs[name] = {
            expires = GetTime() + duration,
            prefab = opts.prefab,
            onstop = opts.onstop,
        }
        if opts.prefab ~= nil and inst.components.debuffable ~= nil then
            inst.components.debuffable:AddDebuff(name, opts.prefab)
        end
        if opts.onstart ~= nil then
            opts.onstart(inst, name)
        end
    end

    if state.task == nil then
        state.task = inst:DoPeriodicTask(1, Tick)
    end
    Publish(inst, state)
    return true
end

return BuffHud

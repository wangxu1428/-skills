-- Relic/medal box: container layout (client + server) and a server-only passive aggregator.
-- Vanilla EQUIPSLOTS is never read or written here; the box is an ordinary container.
local EquipBox = {}

EquipBox.PREFAB = "{{mod_id}}_equip_box"
EquipBox.TAG = "{{mod_id}}_relic"
EquipBox.COLUMNS = 3
EquipBox.ROWS = 3
EquipBox.MODIFIER_KEY = "{{mod_id}}_equip_box"

-- Items opt in by setting: item.passive_speed_mult / item.passive_damage_mult (server side).
local states = setmetatable({}, { __mode = "k" })

local function BuildSlots()
    local slotpos = {}
    for row = EquipBox.ROWS - 1, 0, -1 do
        for column = 0, EquipBox.COLUMNS - 1 do
            slotpos[#slotpos + 1] = Vector3(80 * column - 80 * (EquipBox.COLUMNS - 1) / 2, 80 * row - 80 * (EquipBox.ROWS - 1) / 2, 0)
        end
    end
    return slotpos
end

function EquipBox.ItemTest(container, item, slot)
    return item ~= nil and item:HasTag(EquipBox.TAG)
end

-- Must run on BOTH client and server (modmain). Safe to call repeatedly.
function EquipBox.Register(containers)
    if containers == nil then
        return false
    end
    containers.params = containers.params or {}
    if containers.params[EquipBox.PREFAB] ~= nil then
        return false
    end

    local slotpos = BuildSlots()
    containers.params[EquipBox.PREFAB] = {
        widget = {
            slotpos = slotpos,
            animbank = "ui_chest_3x3",
            animbuild = "ui_chest_3x3",
            pos = Vector3(0, 200, 0),
            side_align_tip = 160,
        },
        type = "chest",
        itemtestfn = EquipBox.ItemTest,
    }

    -- MAXITEMSLOTS is computed once by vanilla; raise (never lower) it for the new layout.
    containers.MAXITEMSLOTS = math.max(containers.MAXITEMSLOTS or 0, #slotpos)
    return true
end

-- Server only: sums passive multipliers of valid relic items in every slot.
function EquipBox.Aggregate(box)
    local totals = { speed = 1, damage = 1, count = 0 }
    local container = box ~= nil and box.components.container or nil
    if container == nil then
        return totals
    end
    for slot = 1, container:GetNumSlots() do
        local item = container:GetItemInSlot(slot)
        if item ~= nil and item:IsValid() and item:HasTag(EquipBox.TAG) then
            totals.count = totals.count + 1
            if type(item.passive_speed_mult) == "number" then
                totals.speed = totals.speed * item.passive_speed_mult
            end
            if type(item.passive_damage_mult) == "number" then
                totals.damage = totals.damage * item.passive_damage_mult
            end
        end
    end
    return totals
end

local function ClearOwner(box, owner)
    if owner == nil or not owner:IsValid() then
        return
    end
    if owner.components.locomotor ~= nil then
        owner.components.locomotor:RemoveExternalSpeedMultiplier(box, EquipBox.MODIFIER_KEY)
    end
    if owner.components.combat ~= nil then
        owner.components.combat.externaldamagemultipliers:RemoveModifier(box, EquipBox.MODIFIER_KEY)
    end
end

function EquipBox.Refresh(box)
    local state = states[box]
    if state == nil or not box:IsValid() then
        return
    end

    local owner = box.components.inventoryitem ~= nil and box.components.inventoryitem:GetGrandOwner() or nil
    if state.owner ~= owner then
        ClearOwner(box, state.owner)
        state.owner = owner
    end
    if owner == nil or not owner:IsValid() then
        return
    end

    local totals = EquipBox.Aggregate(box)
    if owner.components.locomotor ~= nil then
        owner.components.locomotor:SetExternalSpeedMultiplier(box, EquipBox.MODIFIER_KEY, totals.speed)
    end
    if owner.components.combat ~= nil then
        owner.components.combat.externaldamagemultipliers:SetModifier(box, totals.damage, EquipBox.MODIFIER_KEY)
    end
end

function EquipBox.Detach(box)
    local state = states[box]
    if state ~= nil then
        ClearOwner(box, state.owner)
        states[box] = nil
    end
end

-- Server only: wire passive refresh to container and ownership events.
function EquipBox.Attach(inst)
    if TheWorld == nil or not TheWorld.ismastersim or states[inst] ~= nil then
        return false
    end
    states[inst] = { owner = nil }

    local function refresh()
        EquipBox.Refresh(inst)
    end
    for _, event in ipairs({ "itemget", "itemlose", "onputininventory", "ondropped", "equipped", "unequipped" }) do
        inst:ListenForEvent(event, refresh)
    end
    inst:ListenForEvent("onremove", function()
        EquipBox.Detach(inst)
    end)
    return true
end

return EquipBox

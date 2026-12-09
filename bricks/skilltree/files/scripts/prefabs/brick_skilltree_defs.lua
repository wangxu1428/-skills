local SKILLTREE_NAME = "{{mod_id}}"
local FOCUS_SKILL = "{{mod_id}}_focus"
local FOLLOWTHROUGH_SKILL = "{{mod_id}}_followthrough"
local DAMAGE_MODIFIER_KEY = "{{mod_id}}_skilltree"

local function ActivateFollowthrough(inst)
    if not TheWorld.ismastersim then return end
    if inst.components.combat ~= nil then
        inst.components.combat.externaldamagemultipliers:SetModifier(inst, 0.1, DAMAGE_MODIFIER_KEY)
    end
end

local function DeactivateFollowthrough(inst)
    if not TheWorld.ismastersim then return end
    if inst.components.combat ~= nil then
        inst.components.combat.externaldamagemultipliers:RemoveModifier(inst, DAMAGE_MODIFIER_KEY)
    end
end

local function BuildSkills()
    return {
        [FOCUS_SKILL] = {
            title = "Steady Focus",
            description = "An original root node for the character skilltree.",
            icon = "{{mod_id}}_focus",
            pos = { 0, 0 },
            root = true,
            defaultfocus = true,
        },
        [FOLLOWTHROUGH_SKILL] = {
            title = "Follow Through",
            description = "A connected node that increases damage while active.",
            icon = "{{mod_id}}_followthrough",
            pos = { 1, 0 },
            connects = { FOCUS_SKILL },
            onactivate = ActivateFollowthrough,
            ondeactivate = DeactivateFollowthrough,
        },
    }
end

return {
    name = SKILLTREE_NAME,
    BuildSkills = BuildSkills,
    orders = { FOCUS_SKILL, FOLLOWTHROUGH_SKILL },
}

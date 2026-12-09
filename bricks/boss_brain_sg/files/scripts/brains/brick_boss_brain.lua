require("behaviours/chaseandattack")
require("behaviours/wander")
require("behaviours/whilenode")

local MAX_CHASE_TIME = 12
local MAX_CHASE_DISTANCE = 20
local WANDER_DISTANCE = 10
local SPECIAL_COOLDOWN = "{{mod_id}}_special_cooldown"

local function BuildRoot(inst)
    return PriorityNode({
        WhileNode(function()
            local timer = inst.components.timer
            return timer == nil or not timer:TimerExists(SPECIAL_COOLDOWN)
        end, "Attack Ready", ChaseAndAttack(inst, MAX_CHASE_TIME, MAX_CHASE_DISTANCE)),
        Wander(inst, nil, WANDER_DISTANCE),
    }, 0.5)
end

return BuildRoot

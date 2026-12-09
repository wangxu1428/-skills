-- scripts/mymod_actions.lua
-- 由 modmain.lua 通过 modimport("scripts/mymod_actions.lua") 加载（共享模组注册环境）
-- 依赖：已在 modmain.lua 顶层注册 AddReplicableComponent("mymod_interactable")

local Action = GLOBAL.Action
local ActionHandler = GLOBAL.ActionHandler
local STRINGS = GLOBAL.STRINGS

local MYMOD_INTERACT = Action({
    priority = 2,
    rmb = true,
    distance = 2.5,
    mount_valid = false,
})
MYMOD_INTERACT.id = "MYMOD_INTERACT"
MYMOD_INTERACT.str = "Activate"

-- 如需按目标状态动态切换动作文字，启用 strfn 并配对子键表：
-- MYMOD_INTERACT.strfn = function(act)
--     return (act.target ~= nil and act.target:HasTag("mymod_active")) and "DEACTIVATE" or "ACTIVATE"
-- end
-- STRINGS.ACTIONS.MYMOD_INTERACT = { GENERIC = "Activate", ACTIVATE = "Activate", DEACTIVATE = "Deactivate" }

MYMOD_INTERACT.fn = function(act)
    local target = act.target
    local doer = act.doer
    if target == nil or not target:IsValid() or doer == nil or not doer:IsValid() then
        return false
    end

    -- Action.fn 仅在主机执行：重新校验权威条件
    local cmp = target.components.mymod_interactable
    if cmp == nil or not cmp:CanInteract(doer) then
        return false
    end

    return cmp:Interact(doer)
end

AddAction(MYMOD_INTERACT)
if STRINGS.ACTIONS.MYMOD_INTERACT == nil then
    STRINGS.ACTIONS.MYMOD_INTERACT = MYMOD_INTERACT.str
end

-- 客户端也会执行此收集函数：严禁访问 inst.components.*，仅查 replica 与标签
AddComponentAction("SCENE", "mymod_interactable", function(inst, doer, actions, right)
    if not right then
        return
    end
    local replica = inst.replica.mymod_interactable
    if replica ~= nil and replica:CanInteract(doer) then
        table.insert(actions, MYMOD_INTERACT)
    end
end)

-- 主机与客户端玩家 SG 成对绑定，确保开启延迟补偿时预测与权威一致
AddStategraphActionHandler("wilson", ActionHandler(MYMOD_INTERACT, "doshortaction"))
AddStategraphActionHandler("wilson_client", ActionHandler(MYMOD_INTERACT, "doshortaction"))

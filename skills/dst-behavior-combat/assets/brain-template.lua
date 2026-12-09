-- scripts/brains/mymod_creaturebrain.lua
-- 由 EntityScript:SetBrain 通过 require 加载（全局环境，无 GLOBAL）

require("behaviours/chaseandattack")
require("behaviours/doaction")
require("behaviours/leash")
require("behaviours/panic")
require("behaviours/wander")

local MAX_CHASE_TIME = 12
local MAX_CHASE_DIST = 20
local MAX_WANDER_DIST = 10
local LEASH_RETURN_DIST = 14
local LEASH_MAX_DIST = 24

local function GetHomePos(inst)
    return inst.components.knownlocations ~= nil
        and inst.components.knownlocations:GetLocation("home")
        or nil
end

local function ShouldPanic(inst)
    return inst.components.hauntable ~= nil and inst.components.hauntable.panic
        or (inst.components.health ~= nil and inst.components.health.takingfiredamage)
end

local function ShouldReturnHome(inst)
    return not (inst.components.combat ~= nil and inst.components.combat:HasTarget())
end

local MyModCreatureBrain = Class(Brain, function(self, inst)
    Brain._ctor(self, inst)
end)

function MyModCreatureBrain:OnStart()
    local root = PriorityNode({
        -- 1. 紧急避险（着火/作祟恐慌）
        WhileNode(function() return ShouldPanic(self.inst) end, "Panic",
            Panic(self.inst)),

        -- 2. 战斗追击（技能意图可插在此处之上，仅触发事件/动作，不直接算伤害）
        ChaseAndAttack(self.inst, MAX_CHASE_TIME, MAX_CHASE_DIST),

        -- 3. 脱战归巢约束
        WhileNode(function() return ShouldReturnHome(self.inst) end, "ReturnHome",
            Leash(self.inst, GetHomePos, LEASH_MAX_DIST, LEASH_RETURN_DIST)),

        -- 4. 常规巡逻待机
        Wander(self.inst, GetHomePos, MAX_WANDER_DIST),
    }, 0.5)

    self.bt = BT(self.inst, root)
end

function MyModCreatureBrain:OnInitializationComplete()
    if self.inst.components.knownlocations ~= nil then
        self.inst.components.knownlocations:RememberLocation("home", self.inst:GetPosition(), true)
    end
end

return MyModCreatureBrain

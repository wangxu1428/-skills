local events = {
    EventHandler("doattack", function(inst)
        if inst.components.combat ~= nil and inst.components.combat:CanAttack() then
            inst.sg:GoToState("attack")
        end
    end),
    EventHandler("death", function(inst)
        inst.sg:GoToState("death")
    end),
}

local states = {
    State({
        name = "idle",
        tags = { "idle" },
        onenter = function(inst)
            inst.AnimState:PlayAnimation("idle", true)
        end,
    }),
    State({
        name = "attack",
        tags = { "attack", "busy", "caninterrupt" },
        onenter = function(inst)
            inst.AnimState:PlayAnimation("atk")
            inst.Physics:ClearCollidesWith(COLLISION.CHARACTERS)
            if inst.components.timer ~= nil then
                inst.components.timer:StartTimer("{{mod_id}}_special_cooldown", 4)
            end
        end,
        onexit = function(inst)
            inst.Physics:Stop()
            inst.Physics:CollidesWith(COLLISION.CHARACTERS)
            inst.Physics:Teleport(inst.Transform:GetWorldPosition())
        end,
        timeline = {
            TimeEvent(0.3, function(inst)
                if inst.components.combat ~= nil then
                    inst.components.combat:DoAttack()
                end
            end),
            TimeEvent(0.8, function(inst)
                inst.sg:GoToState("idle")
            end),
        },
    }),
    State({
        name = "death",
        tags = { "busy", "dead", "nointerrupt" },
        onenter = function(inst)
            inst.AnimState:PlayAnimation("death")
        end,
        events = {
            EventHandler("animover", function(inst)
                inst:Remove()
            end),
        },
    }),
}

return StateGraph("SG{{mod_id}}_boss", states, events, "idle")

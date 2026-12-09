local build_root = require("brains/{{mod_id}}_boss_brain")

AddBrainPostInit("{{mod_id}}_boss", function(brain)
    brain.bt = BT(brain.inst, build_root(brain.inst))
end)

AddStategraphPostInit("SG{{mod_id}}_boss", function(sg)
    local attack_state = sg.states.attack
    local previous_onexit = attack_state.onexit
    attack_state.onexit = function(inst, ...)
        if previous_onexit ~= nil then
            previous_onexit(inst, ...)
        end
        inst:PushEvent("{{mod_id}}_attack_state_exited")
    end
end)

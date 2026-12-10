local HookChain = require("{{mod_id}}_hook_chain")

-- Example: observe health changes without replacing the vanilla method.
AddComponentPostInit("health", function(self)
    HookChain.HookAfter(self, "DoDelta", function(health, amount)
        if health.inst ~= nil and health.inst:IsValid() then
            health.inst:PushEvent("{{mod_id}}_health_delta", { amount = amount })
        end
    end)
end)

local MeterReplica = Class(function(self, inst)
    self.inst = inst
    self._value = net_ushortint(inst.GUID, "{{mod_id}}_meter.value", "{{mod_id}}_meter_dirty")
    inst:ListenForEvent("{{mod_id}}_meter_dirty", function()
        inst:PushEvent("{{mod_id}}_meter_changed", { value = self:GetValue() })
    end)
end)

function MeterReplica:SetValue(value)
    if TheWorld == nil or not TheWorld.ismastersim then
        return false
    end
    local component = self.inst.components and self.inst.components["{{mod_id}}_meter"]
    return component ~= nil and component:SetValue(value) or false
end

function MeterReplica:GetValue()
    return self._value:value()
end

return MeterReplica

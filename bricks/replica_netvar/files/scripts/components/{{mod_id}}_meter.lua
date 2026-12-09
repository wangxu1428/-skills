local Meter = Class(function(self, inst)
    self.inst = inst
    self._value = net_ushortint(inst.GUID, "{{mod_id}}_meter.value", "{{mod_id}}_meter_dirty")
end)

function Meter:SetValue(value)
    if TheWorld == nil or not TheWorld.ismastersim then
        return false
    end
    if type(value) ~= "number" or value ~= value then
        return false
    end

    self._value:set(math.max(0, math.min(65535, math.floor(value))))
    return true
end

function Meter:GetValue()
    return self._value:value()
end

function Meter:OnSave()
    return {
        schema_version = 1,
        value = self:GetValue(),
    }
end

function Meter:OnLoad(data)
    if type(data) == "table" and data.schema_version == 1 and type(data.value) == "number" then
        self:SetValue(data.value)
    end
end

return Meter

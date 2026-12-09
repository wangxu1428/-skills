local function PerformPulse(act)
    local item = act.invobject
    if item ~= nil and item:IsValid() then
        item:PushEvent("{{mod_id}}_pulse", { doer = act.doer })
        return true
    end
    return false
end

return {
    id = "{{mod_id}}_PULSE",
    name = "Pulse",
    fn = PerformPulse,
}

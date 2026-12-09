-- Optional atlas registration belongs at modmain load time when the atlas is supplied.
-- AddMinimapAtlas("images/{{mod_id}}_minimap.xml")

AddPrefabPostInit("world", function(inst)
    if not TheWorld.ismastersim then
        return
    end

    inst:DoTaskInTime(0, function(world)
        if not world:IsValid() then
            return
        end
        local state = world.components["{{mod_id}}_retrofit_state"]
        if state == nil or state.completed then
            return
        end
        if type(state.FindCandidate) ~= "function" or type(state.Place) ~= "function" then
            return
        end

        local attempts = 0
        while attempts < 8 and not state.completed do
            attempts = attempts + 1
            local candidate = state:FindCandidate(attempts)
            if candidate ~= nil and state:Place(candidate) then
                state.completed = true
            end
        end
    end)
end)

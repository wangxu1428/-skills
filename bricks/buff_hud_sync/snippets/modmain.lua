local G = GLOBAL
local BuffHud = require("{{mod_id}}_buff_hud")

-- Netvar creation must be identical on client and server.
AddPlayerPostInit(function(inst)
    BuffHud.AttachNetvar(inst)

    if not G.TheWorld.ismastersim then
        return
    end

    -- Example trigger: eating a food tagged "{{mod_id}}_buff_food" grants a 20s speed buff.
    inst:ListenForEvent("oneat", function(player, data)
        local food = data ~= nil and data.food or nil
        if food == nil or not food:HasTag("{{mod_id}}_buff_food") then
            return
        end
        BuffHud.Apply(player, "{{mod_id}}_demo", 20, {
            onstart = function(target, name)
                if target.components.locomotor ~= nil then
                    target.components.locomotor:SetExternalSpeedMultiplier(target, name, 1.15)
                end
            end,
            onstop = function(target, name)
                if target:IsValid() and target.components.locomotor ~= nil then
                    target.components.locomotor:RemoveExternalSpeedMultiplier(target, name)
                end
            end,
        })
    end)
end)

AddClassPostConstruct("widgets/statusdisplays", function(self)
    if self.owner == nil then
        return
    end
    local BuffBadge = require("widgets/{{mod_id}}_buff_badge")
    -- TODO_EDIT_HERE: adjust the badge position.
    self.{{mod_id}}_buff_badge = self:AddChild(BuffBadge(self.owner))
    self.{{mod_id}}_buff_badge:SetPosition(0, -125, 0)
end)

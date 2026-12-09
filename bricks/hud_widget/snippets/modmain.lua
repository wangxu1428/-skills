local HudWidget = require("widgets/{{mod_id}}_hud_widget")

AddClassPostConstruct("widgets/controls", function(self)
    if self.{{mod_id}}_hud_widget ~= nil then return end
    if self.topright_root == nil then return end

    local widget = self.topright_root:AddChild(HudWidget())
    widget:SetPosition(-110, -48, 0)
    self.{{mod_id}}_hud_widget = widget
end)

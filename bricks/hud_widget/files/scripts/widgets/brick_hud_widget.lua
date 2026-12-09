local Widget = require("widgets/widget")
local Image = require("widgets/image")
local Text = require("widgets/text")

local HudWidget = Class(Widget, function(self)
    Widget._ctor(self, "{{mod_id}}_HudWidget")

    self:SetScale(1, 1, 1)
    self.frame = self:AddChild(Image("images/global.xml", "square.tex"))
    self.frame:SetSize(190, 72)
    self.frame:SetTint(0.11, 0.09, 0.07, 0.94)

    self.content = self:AddChild(Widget("{{mod_id}}_HudWidgetContent"))
    self.content:SetScissor(-88, -30, 176, 60)
    self.label = self.content:AddChild(Text(BODYTEXTFONT, 22, ""))
    self.label:SetColour(0.91, 0.86, 0.72, 1)
    self.label:SetPosition(0, 0)
end)

function HudWidget:OnShow()
    Widget.OnShow(self)
    self:StartUpdating()
end

function HudWidget:OnHide()
    self:StopUpdating()
    Widget.OnHide(self)
end

function HudWidget:OnUpdate(dt)
    self.elapsed = (self.elapsed or 0) + dt
end

function HudWidget:Kill()
    self:StopUpdating()
    if self.content ~= nil then
        self.content:SetScissor(0, 0, 0, 0)
    end
    Widget.Kill(self)
end

return HudWidget

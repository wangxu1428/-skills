-- Client HUD countdown badge. Updating only runs while the badge is visible.
local Widget = require("widgets/widget")
local Text = require("widgets/text")
local BuffHud = require("{{mod_id}}_buff_hud")

local POLL_PERIOD = 0.25

local BuffBadge = Class(Widget, function(self, owner)
    Widget._ctor(self, "{{mod_id}}_buff_badge")
    self.owner = owner
    self.elapsed = 0
    self.remaining = -1
    self.label = self:AddChild(Text(NUMBERFONT, 32, ""))

    self._ondirty = function()
        self:Refresh()
    end
    self.owner:ListenForEvent(BuffHud.DIRTY_EVENT, self._ondirty)

    self:Hide()
    self:Refresh()
end)

function BuffBadge:Refresh()
    if self.owner == nil then
        return
    end
    local secs = BuffHud.GetRemaining(self.owner)
    if secs ~= self.remaining then
        self.remaining = secs
        self.label:SetString(secs > 0 and (tostring(secs) .. "s") or "")
    end
    if secs > 0 then
        if not self.shown then
            self:Show()
        end
    elseif self.shown then
        self:Hide()
    end
end

function BuffBadge:OnShow()
    self:StartUpdating()
end

function BuffBadge:OnHide()
    self:StopUpdating()
end

function BuffBadge:OnUpdate(dt)
    self.elapsed = self.elapsed + dt
    if self.elapsed >= POLL_PERIOD then
        self.elapsed = 0
        self:Refresh()
    end
end

function BuffBadge:Kill()
    self:StopUpdating()
    if self.owner ~= nil then
        self.owner:RemoveEventCallback(BuffHud.DIRTY_EVENT, self._ondirty)
        self.owner = nil
    end
    Widget.Kill(self)
end

return BuffBadge

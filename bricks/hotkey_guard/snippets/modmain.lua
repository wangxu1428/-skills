local HotkeyGuard = require("{{mod_id}}_hotkey_guard")
local key_name = "KEY_F"
local key_const = GLOBAL.rawget(GLOBAL, key_name)

if key_const ~= nil then
    AddClassPostConstruct("widgets/controls", function(self)
        local owner = self.owner or ThePlayer
        if owner == nil or self.{{mod_id}}_hotkey_handle ~= nil then return end
        self.{{mod_id}}_hotkey_handle = HotkeyGuard.RegisterToggleKey(owner, key_const, function(player)
            player.{{mod_id}}_toggle_requested = not player.{{mod_id}}_toggle_requested
        end)
        local old_kill = self.Kill
        self.Kill = function(widget, ...)
            local handle = widget.{{mod_id}}_hotkey_handle
            if handle ~= nil then handle:Remove() end
            widget.{{mod_id}}_hotkey_handle = nil
            if old_kill ~= nil then return old_kill(widget, ...) end
        end
    end)
end

local HotkeyGuard = {}

function HotkeyGuard.CanToggle(owner)
    if owner == nil then return false end
    local hud = owner.HUD
    if hud == nil then return false end
    if hud.HasInputFocus ~= nil and hud:HasInputFocus() then
        return false
    end
    if hud.IsChatInputScreenOpen ~= nil and hud:IsChatInputScreenOpen() then
        return false
    end
    if hud.IsConsoleScreenOpen ~= nil and hud:IsConsoleScreenOpen() then
        return false
    end
    return true
end

function HotkeyGuard.RegisterToggleKey(owner, key_const, callback)
    if key_const == nil or type(callback) ~= "function" or TheInput == nil then return nil end
    local function on_key()
        if HotkeyGuard.CanToggle(owner) then callback(owner) end
    end
    local raw_handle = TheInput:AddKeyDownHandler(key_const, on_key)

    local handle = {removed = false}
    function handle:Remove()
        if self.removed then return end
        self.removed = true
        if raw_handle ~= nil and raw_handle.Remove ~= nil then
            raw_handle:Remove()
        elseif TheInput ~= nil and TheInput.RemoveKeyDownHandler ~= nil then
            TheInput:RemoveKeyDownHandler(key_const, on_key)
        end
    end
    return handle
end

return HotkeyGuard

-- scripts/components/mymod_state_replica.lua
-- 须在 modmain.lua 顶层先调用 AddReplicableComponent("mymod_state")

local MyModState = Class(function(self, inst)
    self.inst = inst
    -- 所有 netvar 名称带模组前缀，dirty 事件仅用于客户端刷新通知
    self._enabled = net_bool(inst.GUID, "mymod_state._enabled", "mymod_state_dirty")
    self._charge = net_byte(inst.GUID, "mymod_state._charge", "mymod_state_dirty")
end)

function MyModState:SetEnabled(enabled)
    if TheWorld.ismastersim then
        self._enabled:set(enabled == true)
    end
end

function MyModState:IsEnabled()
    return self._enabled:value()
end

function MyModState:SetCharge(val)
    if TheWorld.ismastersim then
        self._charge:set(math.clamp(math.floor(val or 0), 0, 255))
    end
end

function MyModState:GetCharge()
    return self._charge:value()
end

return MyModState

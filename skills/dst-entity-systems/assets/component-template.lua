-- scripts/components/mymod_state.lua
-- 由 EntityScript:AddComponent 通过 require 加载（全局环境，无 GLOBAL）

local SCHEMA_VERSION = 1

local MyModState = Class(function(self, inst)
    self.inst = inst
    self.enabled = false
    self.charge = 0
    self.max_charge = 100
    self._task = nil
    self._linked = nil

    -- 兼容组件移除后重新挂载：Replica 会被复用，构造时必须同步默认值
    self:_SyncReplica()
end)

function MyModState:_SyncReplica()
    local replica = self.inst.replica ~= nil and self.inst.replica.mymod_state or nil
    if replica ~= nil then
        replica:SetEnabled(self.enabled)
        replica:SetCharge(self.charge)
    end
end

function MyModState:SetEnabled(enabled)
    enabled = enabled == true
    if self.enabled == enabled then
        return
    end
    self.enabled = enabled
    self:_SyncReplica()
    -- 服务端领域事件与 netvar dirty 事件使用不同名称，防止双端 data 契约冲突
    self.inst:PushEvent("mymod_state_changed", { enabled = enabled })
end

function MyModState:IsEnabled()
    return self.enabled
end

function MyModState:SetCharge(val)
    val = math.clamp(math.floor(val or 0), 0, self.max_charge)
    if self.charge == val then
        return
    end
    self.charge = val
    self:_SyncReplica()
end

function MyModState:GetCharge()
    return self.charge
end

function MyModState:LinkEntity(target)
    if self._linked == target then
        return
    end
    if self._linked ~= nil and self._on_linked_removed ~= nil then
        self.inst:RemoveEventCallback("onremove", self._on_linked_removed, self._linked)
    end
    self._linked = (target ~= nil and target:IsValid()) and target or nil
    if self._linked ~= nil then
        self._on_linked_removed = function()
            self._linked = nil
        end
        self.inst:ListenForEvent("onremove", self._on_linked_removed, self._linked)
    end
end

function MyModState:OnSave()
    if not self.enabled and self.charge == 0 and self._linked == nil then
        return nil
    end
    local data = {
        schema_version = SCHEMA_VERSION,
        enabled = self.enabled,
        charge = self.charge,
    }
    local refs = nil
    if self._linked ~= nil and self._linked:IsValid() then
        data.linked_guid = self._linked.GUID
        refs = { self._linked.GUID }
    end
    return data, refs
end

function MyModState:OnLoad(data)
    if data == nil then
        return
    end
    self:SetEnabled(data.enabled == true)
    self:SetCharge(data.charge or 0)
end

function MyModState:LoadPostPass(newents, data)
    if data ~= nil and data.linked_guid ~= nil then
        local entry = newents[data.linked_guid]
        self:LinkEntity(entry ~= nil and entry.entity or nil)
    end
end

function MyModState:LongUpdate(dt)
    if dt == nil or dt <= 0 or not self.enabled then
        return
    end
    -- 示例：离线期间缓慢充能并做上界夹紧
    self:SetCharge(self.charge + math.min(dt, 480) * 0.1)
end

function MyModState:OnRemoveFromEntity()
    if self._task ~= nil then
        self._task:Cancel()
        self._task = nil
    end
    self:LinkEntity(nil)
end

function MyModState:GetDebugString()
    return string.format("enabled=%s charge=%d/%d", tostring(self.enabled), self.charge, self.max_charge)
end

return MyModState

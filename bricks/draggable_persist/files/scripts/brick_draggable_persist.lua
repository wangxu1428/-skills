local DraggablePersist = {}
local json = require("json")
local storage_key = "{{mod_id}}_widget_positions"
local positions = {}

local function clamp(value, low, high)
    return math.max(low, math.min(high, value))
end

local function save_positions()
    TheSim:SetPersistentString(storage_key, json.encode(positions), false)
end

local function apply_position(widget, position)
    widget:SetPosition(position.x, position.y, 0)
end

function DraggablePersist.ResetPosition(widget, persist_key, default_pos)
    local position = {x = default_pos.x or 0, y = default_pos.y or 0}
    positions[persist_key] = position
    apply_position(widget, position)
    save_positions()
end

function DraggablePersist.AttachDraggable(widget, persist_key, default_pos)
    local fallback = {x = default_pos.x or 0, y = default_pos.y or 0}
    TheSim:GetPersistentString(storage_key, function(success, data)
        if success and data ~= nil and data ~= "" then
            local ok, decoded = pcall(json.decode, data)
            if ok and type(decoded) == "table" and type(decoded[persist_key]) == "table" then
                local saved = decoded[persist_key]
                fallback.x = tonumber(saved.x) or fallback.x
                fallback.y = tonumber(saved.y) or fallback.y
            end
        end
        positions[persist_key] = fallback
        apply_position(widget, fallback)
    end)

    local drag = {active = false, start_x = 0, start_y = 0, origin_x = 0, origin_y = 0}
    function drag:Begin(screen_x, screen_y)
        self.active = true
        self.start_x, self.start_y = screen_x, screen_y
        self.origin_x, self.origin_y = fallback.x, fallback.y
    end
    function drag:Move(screen_x, screen_y)
        if not self.active then return end
        local sw, sh = TheSim:GetScreenSize()
        local scale = (sh / 720.0) * TheFrontEnd:GetHUDScale()
        local position = {
            x = clamp(self.origin_x + (screen_x - self.start_x) / scale, -1200, 1200),
            y = clamp(self.origin_y + (screen_y - self.start_y) / scale, -700, 700),
        }
        fallback = position
        positions[persist_key] = position
        apply_position(widget, position)
    end
    function drag:End()
        if not self.active then return end
        self.active = false
        save_positions()
    end
    function drag:ResetPosition()
        DraggablePersist.ResetPosition(widget, persist_key, default_pos)
        fallback = positions[persist_key]
    end
    widget.{{mod_id}}_drag = drag
    return drag
end

return DraggablePersist

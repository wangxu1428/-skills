local ContainerUI = {}

function ContainerUI.BuildSlotPositions(columns, rows, spacing_x, spacing_y)
    local slotpos = {}
    local xgap, ygap = spacing_x or 80, spacing_y or 80
    for row = 0, rows - 1 do
        for column = 0, columns - 1 do
            slotpos[#slotpos + 1] = Vector3((column - (columns - 1) / 2) * xgap, ((rows - 1) / 2 - row) * ygap, 0)
        end
    end
    return slotpos
end

function ContainerUI.Register(containers, prefab, columns, rows, itemtestfn)
    if containers == nil or type(prefab) ~= "string" then return false end
    containers.params = containers.params or {}
    if containers.params[prefab] ~= nil then return false end
    local slotpos = ContainerUI.BuildSlotPositions(columns, rows)
    containers.MAXITEMSLOTS = math.max(containers.MAXITEMSLOTS or 0, #slotpos)
    containers.params[prefab] = {
        widget = {slotpos = slotpos, pos = Vector3(0, 200, 0)},
        type = "chest",
        itemtestfn = itemtestfn or function(container, item, slot)
            return item ~= nil and not item:HasTag("irreplaceable")
        end,
    }
    return true
end

return ContainerUI

-- Cooperative method hook chaining.
-- Saves the previous function, always keeps the chain intact and refuses to
-- hook the same (target, method) pair twice. Marker state is module-local.
local HookChain = {}

-- Weak-keyed so hooked targets can still be garbage collected.
local hooked = setmetatable({}, { __mode = "k" })

local function Passthrough()
end

function HookChain.IsHooked(target, method_name)
    local marks = hooked[target]
    return marks ~= nil and marks[method_name] == true
end

-- wrapper(old_fn, ...) must call old_fn itself and return what the chain should return.
function HookChain.HookMethod(target, method_name, wrapper)
    if type(target) ~= "table" or type(method_name) ~= "string" or type(wrapper) ~= "function" then
        return false
    end
    if HookChain.IsHooked(target, method_name) then
        return false
    end

    local old_fn = target[method_name]
    if old_fn ~= nil and type(old_fn) ~= "function" then
        return false
    end
    if old_fn == nil then
        old_fn = Passthrough
    end

    local marks = hooked[target]
    if marks == nil then
        marks = {}
        hooked[target] = marks
    end
    marks[method_name] = true

    target[method_name] = function(...)
        return wrapper(old_fn, ...)
    end
    return true
end

-- Runs the previous function first, then after_fn(...) with the same arguments.
function HookChain.HookAfter(target, method_name, after_fn)
    if type(after_fn) ~= "function" then
        return false
    end
    return HookChain.HookMethod(target, method_name, function(old_fn, ...)
        local results = { old_fn(...) }
        after_fn(...)
        return unpack(results)
    end)
end

return HookChain

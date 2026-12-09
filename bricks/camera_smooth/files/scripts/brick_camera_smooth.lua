local CameraSmooth = {}

local GAINS = {gentle = 3.5, balanced = 6.5, snappy = 11}

function CameraSmooth.Damp(current, target, gain, dt)
    local alpha = 1 - math.exp(-math.max(0, gain) * math.max(0, dt))
    return current + (target - current) * alpha
end

function CameraSmooth.CreateVelocityFilter()
    return {step = 1 / 30, elapsed = 0, x = 0, y = 0, z = 0, initialized = false}
end

function CameraSmooth.InterpolateTargetVelocity(filter, velocity, dt, strength)
    filter.elapsed = filter.elapsed + math.max(0, dt)
    local alpha = 1 - math.exp(-math.max(0, strength or 6.5) * filter.step)
    if not filter.initialized then
        filter.x, filter.y, filter.z = velocity.x, velocity.y, velocity.z
        filter.initialized = true
    end
    while filter.elapsed >= filter.step do
        filter.elapsed = filter.elapsed - filter.step
        filter.x = filter.x + (velocity.x - filter.x) * alpha
        filter.y = filter.y + (velocity.y - filter.y) * alpha
        filter.z = filter.z + (velocity.z - filter.z) * alpha
    end
    return {x = filter.x, y = filter.y, z = filter.z}
end

function CameraSmooth.GainForStrength(strength)
    return GAINS[strength] or GAINS.balanced
end

function CameraSmooth.HoverZoomAllowed(is_hovering_ui)
    return not is_hovering_ui
end

return CameraSmooth

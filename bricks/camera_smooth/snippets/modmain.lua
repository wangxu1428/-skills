local CameraSmooth = require("{{mod_id}}_camera_smooth")
local smooth_enabled = GetModConfigData("smooth_camera") ~= false
local damping_strength = GetModConfigData("damping_strength") or "balanced"
local damping_gain = CameraSmooth.GainForStrength(damping_strength)

if smooth_enabled then
    AddClassPostConstruct("cameras/followcamera", function(self)
        local old_update = self.Update
        self.Update = function(camera, dt, ...)
            local results = {old_update(camera, dt, ...)}
            local velocity = camera.targetvel
            if velocity ~= nil then
                camera.{{mod_id}}_velocity_filter = camera.{{mod_id}}_velocity_filter or CameraSmooth.CreateVelocityFilter()
                local smoothed = CameraSmooth.InterpolateTargetVelocity(
                    camera.{{mod_id}}_velocity_filter,
                    {x = velocity.x, y = velocity.y, z = velocity.z},
                    dt,
                    damping_gain
                )
                camera.targetvel = Vector3(smoothed.x, smoothed.y, smoothed.z)
            end
            camera.{{mod_id}}_smooth_dt = dt
            camera.{{mod_id}}_damping_gain = damping_gain
            return unpack(results)
        end
    end)
end

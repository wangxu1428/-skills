local persistence = require("{{mod_id}}_persistence")

local migrations = {
    [0] = function(data)
        return { schema_version = 1, charge = data.charge or data.old_charge or 0 }
    end,
}

-- Call from the constructor of a mod-owned component, passing its own state accessors.
local function attach_mod_owned_persistence(component)
    return persistence.Attach(
        component,
        1,
        migrations,
        "{{mod_id}}",
        function(self)
            return { charge = self.charge or 0 }
        end,
        function(self, data)
            self.charge = data.charge or 0
        end
    )
end

-- Example integration point: attach_mod_owned_persistence(component_instance)

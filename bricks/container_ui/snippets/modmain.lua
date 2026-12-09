local ContainerUI = require("{{mod_id}}_container_ui")
local containers = GLOBAL.require("containers")

ContainerUI.Register(containers, "{{mod_id}}_container", 4, 3, function(container, item, slot)
    return item ~= nil and not item:HasTag("irreplaceable")
end)

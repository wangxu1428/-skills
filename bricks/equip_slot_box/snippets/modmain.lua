local G = GLOBAL
local EquipBox = require("{{mod_id}}_equip_box")

-- Container params must be registered on BOTH client and server.
EquipBox.Register(require("containers"))

-- TODO_EDIT_HERE: ship a prefab named "{{mod_id}}_equip_box" (container component, tag "{{mod_id}}_relic" items).
AddPrefabPostInit(EquipBox.PREFAB, function(inst)
    if G.TheWorld.ismastersim then
        EquipBox.Attach(inst)
    end
end)

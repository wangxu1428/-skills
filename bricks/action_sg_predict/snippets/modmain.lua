local pulse_action = require("actions/{{mod_id}}_pulse")
local action_id = pulse_action.id

AddAction(action_id, pulse_action.name, pulse_action.fn)
AddComponentAction("INVENTORY", "inventoryitem", function(inst, doer, actions, right)
    if not right and inst:HasTag("{{mod_id}}_pulse_item") then
        table.insert(actions, ACTIONS[action_id])
    end
end)

AddStategraphActionHandler("wilson", ActionHandler(ACTIONS[action_id], "dolongaction"))
AddStategraphActionHandler("wilson_client", ActionHandler(ACTIONS[action_id], "dolongaction"))

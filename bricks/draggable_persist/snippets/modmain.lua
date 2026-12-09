local DraggablePersist = require("{{mod_id}}_draggable_persist")

GLOBAL.rawset(GLOBAL, "{{mod_id}}_AttachDraggable", DraggablePersist.AttachDraggable)
GLOBAL.rawset(GLOBAL, "{{mod_id}}_ResetWidgetPosition", DraggablePersist.ResetPosition)

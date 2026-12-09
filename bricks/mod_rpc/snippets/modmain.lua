local rpc = require("{{mod_id}}_rpc")
local namespace = "{{mod_id}}"

AddModRPCHandler(namespace, "interact", rpc.HandleServerInteract)
AddClientModRPCHandler(namespace, "notify", rpc.HandleClientNotice)
AddShardModRPCHandler(namespace, "shard_notice", rpc.HandleShardNotice)

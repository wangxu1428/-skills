local MOD_ID = "{{mod_id}}"
local MAX_VERSION = 2147483647
local next_version = 0
local last_version_by_shard = {}

local function NextVersion()
    next_version = next_version + 1
    if next_version > MAX_VERSION then
        next_version = 1
    end
    return next_version
end

local function SendShardSync(event_name, userid)
    if type(event_name) ~= "string" or #event_name > 32
        or (userid ~= nil and (type(userid) ~= "string" or #userid > 128)) then
        return
    end

    local target_shard = nil
    if not TheWorld.ismastershard then
        -- DST assigns shard id 1 to the master shard.
        target_shard = 1
    end
    SendModRPCToShard(
        GetShardModRPC(MOD_ID, "player_migration"),
        target_shard,
        event_name,
        userid or "",
        NextVersion()
    )
end

AddShardModRPCHandler(MOD_ID, "player_migration", function(shardid, event_name, userid, version)
    if type(shardid) ~= "number" or shardid < 0 or shardid % 1 ~= 0 then
        return
    end
    if type(event_name) ~= "string" or (event_name ~= "ms_playerjoined" and event_name ~= "ms_playerleft" and event_name ~= "shardconnected") then
        return
    end
    if type(userid) ~= "string" or #userid > 128 then
        return
    end
    if type(version) ~= "number" or version < 1 or version > MAX_VERSION or version % 1 ~= 0 then
        return
    end

    local last_version = last_version_by_shard[shardid] or 0
    if version <= last_version then
        return
    end
    last_version_by_shard[shardid] = version

    TheWorld:PushEvent(MOD_ID .. "_shard_sync", {
        shardid = shardid,
        event = event_name,
        userid = userid,
        version = version,
    })
end)

AddPrefabPostInit("world", function(inst)
    if not TheWorld.ismastersim then
        return
    end

    inst:ListenForEvent("shardconnected", function()
        SendShardSync("shardconnected", "")
    end)
    inst:ListenForEvent("ms_playerjoined", function(_, player)
        if player ~= nil and player:IsValid() and type(player.userid) == "string" then
            SendShardSync("ms_playerjoined", player.userid)
        end
    end)
    inst:ListenForEvent("ms_playerleft", function(_, player)
        if player ~= nil and player:IsValid() and type(player.userid) == "string" then
            SendShardSync("ms_playerleft", player.userid)
        end
    end)
end)

return {
    SendShardSync = SendShardSync,
}

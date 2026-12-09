local REQUEST_COOLDOWN = 0.5
local last_request_by_userid = {}

local function HandleServerInteract(player, target, amount)
    if player == nil or not player:IsValid() or player:HasTag("playerghost") then
        return
    end
    if target == nil or target.IsValid == nil or not target:IsValid() then
        return
    end
    if type(amount) ~= "number" or amount ~= amount or amount < 1 or amount > 20 then
        return
    end
    if not player:IsNear(target, 6) then
        return
    end

    local userid = player.userid
    if type(userid) ~= "string" or userid == "" then
        return
    end
    local now = GetTime()
    local last_request = last_request_by_userid[userid]
    if last_request ~= nil and now - last_request < REQUEST_COOLDOWN then
        return
    end
    last_request_by_userid[userid] = now

    -- Add server-authoritative behavior here after checking ownership and cooldown.
end

local function HandleClientNotice(code)
    if type(code) ~= "string" or #code > 32 then
        return
    end

    -- Client callback is for presentation only.
end

local function HandleShardNotice(shardid, code)
    if type(shardid) ~= "number" or shardid < 0 or shardid % 1 ~= 0 then
        return
    end
    if type(code) ~= "string" or #code > 32 then
        return
    end

    -- Treat shard input as untrusted plain data and handle it idempotently.
end

local function SendServerInteract(target, amount)
    if target ~= nil and target.IsValid ~= nil and target:IsValid()
        and type(amount) == "number" and amount == amount and amount >= 1 and amount <= 20 then
        SendModRPCToServer(GetModRPC("{{mod_id}}", "interact"), target, amount)
        return true
    end
    return false
end

local function SendClientNotice(userid, code)
    if (userid == nil or type(userid) == "string") and type(code) == "string" and #code <= 32 then
        SendModRPCToClient(GetClientModRPC("{{mod_id}}", "notify"), userid, code)
        return true
    end
    return false
end

local function SendShardNotice(shardid, code)
    if (shardid == nil or type(shardid) == "number") and type(code) == "string" and #code <= 32 then
        SendModRPCToShard(GetShardModRPC("{{mod_id}}", "shard_notice"), shardid, code)
        return true
    end
    return false
end

return {
    HandleServerInteract = HandleServerInteract,
    HandleClientNotice = HandleClientNotice,
    HandleShardNotice = HandleShardNotice,
    SendServerInteract = SendServerInteract,
    SendClientNotice = SendClientNotice,
    SendShardNotice = SendShardNotice,
}

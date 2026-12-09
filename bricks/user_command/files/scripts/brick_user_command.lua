AddUserCommand("{{mod_id}}_status", {
    prettyname = "Status",
    desc = "Show a short status message.",
    permission = COMMAND_PERMISSION.USER,
    slash = true,
    usermenu = false,
    serverfn = function(params, caller)
        if caller == nil or not caller:IsValid() or caller.components == nil then
            return
        end
        if caller.components.talker ~= nil then
            caller.components.talker:Say("Status command received.")
        end
    end,
})

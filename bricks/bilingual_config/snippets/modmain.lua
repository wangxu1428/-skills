local rawget_global = GLOBAL.rawget
local global = GLOBAL
local locale_api = rawget_global(global, "LOC")
local code = nil
if locale_api ~= nil then
    local get_code = rawget_global(locale_api, "GetLocaleCode")
    if type(get_code) == "function" then
        code = get_code()
    end
end

if code ~= "zh" and code ~= "zhr" and code ~= "zht" then
    code = "en"
else
    code = "zh"
end

local bind_strings = require("{{mod_id}}_i18n")
local strings = rawget_global(global, "STRINGS")
if type(strings) == "table" then
    bind_strings(strings, code)
end

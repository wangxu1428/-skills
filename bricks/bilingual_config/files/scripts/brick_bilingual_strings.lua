local translations = {
    en = {
        title = "Welcome",
        description = "Your mod is ready.",
    },
    zh = {
        title = "欢迎",
        description = "模组已就绪。",
    },
}

return function(strings, locale_code)
    local selected = translations[locale_code]
    if selected == nil then
        selected = translations.en
    end

    strings["{{MOD_ID_UPPER}}_TITLE"] = selected.title
    strings["{{MOD_ID_UPPER}}_DESCRIPTION"] = selected.description
end

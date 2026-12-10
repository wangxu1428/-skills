-- Loaded with modimport() from modmain.lua, so it runs on BOTH client and server.
-- Recipes, filters and prototyper defs must exist on both sides.
local G = GLOBAL
local TECH = G.TECH
local STRINGS = G.STRINGS
local Ingredient = G.Ingredient

local FILTER = "{{MOD_ID_UPPER}}_STATION"
local STATION_PREFAB = "{{mod_id}}_station"
local RECIPE = "{{mod_id}}_station_rope"

local is_zh = false
local locale_api = G.rawget(G, "LOC")
if locale_api ~= nil and type(locale_api.GetLocaleCode) == "function" then
    local code = locale_api.GetLocaleCode()
    is_zh = code == "zh" or code == "zhr" or code == "zht"
end

local function L(zh, en)
    if is_zh then
        return zh
    end
    return en
end

-- Custom crafting filter tab.
AddRecipeFilter({
    name = FILTER,
    atlas = "images/crafting_menu_icons.xml",
    image = "filter_modded.tex",
})
STRINGS.UI.CRAFTING_FILTERS[FILTER] = L("自定义制作站", "Custom Station")

-- Prototyper definition for a mod-owned station prefab (TODO_EDIT_HERE: ship the
-- "{{mod_id}}_station" prefab with a prototyper component using a vanilla tech tree).
AddPrototyperDef(STATION_PREFAB, {
    icon_atlas = "images/crafting_menu_icons.xml",
    icon_image = "station_crafting_table.tex",
    is_crafting_station = true,
    action_str = "USE",
    filter_text = L("自定义制作站", "Custom Station"),
})

-- Sample recipe: crafted in the custom filter, produces vanilla rope.
AddRecipe2(RECIPE, {
    Ingredient("cutgrass", 3),
    Ingredient("twigs", 1),
}, TECH.SCIENCE_ONE, {
    product = "rope",
    numtogive = 2,
    description = RECIPE,
    image = "rope.tex",
}, { FILTER })

STRINGS.NAMES[string.upper(RECIPE)] = L("站台绳索", "Station Rope")
STRINGS.RECIPE_DESC[string.upper(RECIPE)] = L("在自定义制作站中编织绳索。", "Braid rope at the custom station.")
STRINGS.NAMES[string.upper(STATION_PREFAB)] = L("自定义制作站", "Custom Station")

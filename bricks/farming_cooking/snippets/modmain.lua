local G = GLOBAL
local Cooking = require("{{mod_id}}_cooking")
local STRINGS = G.STRINGS
local TUNING = G.TUNING

-- Register the prefab file (file scripts/prefabs/{{mod_id}}_herb.lua defines the herb and the dish).
PrefabFiles = PrefabFiles or {}
local prefab_registered = false
for _, existing in ipairs(PrefabFiles) do
    if existing == "{{mod_id}}_herb" then
        prefab_registered = true
    end
end
if not prefab_registered then
    table.insert(PrefabFiles, "{{mod_id}}_herb")
end

-- Custom ingredient: counts as a veggie and carries the mod-owned herb tag.
AddIngredientValues({ Cooking.HERB }, { veggie = 1, [Cooking.HERB] = 1 }, false, false)

-- Dish recipes must exist on BOTH client (cookbook) and server (cooking).
local function MakeDishRecipe()
    return {
        name = Cooking.DISH,
        test = Cooking.DishTest,
        priority = 5,
        weight = 1,
        foodtype = G.FOODTYPE.VEGGIE,
        health = TUNING.HEALING_MED,
        hunger = TUNING.CALORIES_MED,
        sanity = TUNING.SANITY_TINY,
        perishtime = TUNING.PERISH_MED,
        cooktime = 1,
    }
end
AddCookerRecipe("cookpot", MakeDishRecipe())
AddCookerRecipe("portablecookpot", MakeDishRecipe())

local is_zh = false
local locale_api = G.rawget(G, "LOC")
if locale_api ~= nil and type(locale_api.GetLocaleCode) == "function" then
    local code = locale_api.GetLocaleCode()
    is_zh = code == "zh" or code == "zhr" or code == "zht"
end

local herb_key = string.upper(Cooking.HERB)
local dish_key = string.upper(Cooking.DISH)
STRINGS.NAMES[herb_key] = is_zh and "田野草药" or "Field Herb"
STRINGS.NAMES[dish_key] = is_zh and "草药浓汤" or "Herb Stew"
STRINGS.CHARACTERS.GENERIC.DESCRIBE[herb_key] = is_zh and "随季节变化的香草。" or "A herb that follows the seasons."
STRINGS.CHARACTERS.GENERIC.DESCRIBE[dish_key] = is_zh and "热腾腾的草药浓汤。" or "A steaming herb stew."

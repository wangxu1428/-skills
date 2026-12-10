-- Shared cooking data: ingredient/dish ids, crockpot test and season bonus table.
local Cooking = {}

Cooking.HERB = "{{mod_id}}_herb"
Cooking.DISH = "{{mod_id}}_herb_stew"

-- Health multiplier of the herb per season (unknown seasons fall back to 1).
Cooking.SEASON_BONUS = {
    autumn = 1.25,
    winter = 1,
    spring = 1.5,
    summer = 0.75,
}

function Cooking.GetSeasonBonus(season)
    return Cooking.SEASON_BONUS[season] or 1
end

-- Crockpot recipe test: at least two herbs, nothing meaty or inedible.
function Cooking.DishTest(cooker, names, tags)
    return tags ~= nil
        and tags[Cooking.HERB] ~= nil
        and tags[Cooking.HERB] >= 2
        and not tags.meat
        and not tags.inedible
end

return Cooking

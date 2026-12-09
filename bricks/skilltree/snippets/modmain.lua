local defs = require("prefabs/skilltree_defs")
local skilltree = require("prefabs/{{mod_id}}_skilltree_defs")
-- Replace {{character}} with the exact character prefab id when integrating.
local character = "{{mod_id}}_character"

if defs.SKILLTREE_METAINFO[character] == nil then
    local skills = skilltree.BuildSkills()
    defs.CreateSkillTreeFor(character, skills)
    defs.SKILLTREE_ORDERS[character] = skilltree.orders
end

-- Optional UI asset registration belongs in modmain.lua after providing the atlases.
-- RegisterSkilltreeBGForCharacter("images/skilltree_{{mod_id}}.xml", character)
-- RegisterSkilltreeIconsAtlas("images/skilltree_{{mod_id}}.xml", "{{mod_id}}_focus.tex")
-- RegisterSkilltreeIconsAtlas("images/skilltree_{{mod_id}}.xml", "{{mod_id}}_followthrough.tex")

local function CopyTable(source)
    local copy = {}
    for key, value in pairs(source) do
        copy[key] = value
    end
    return copy
end

if WORLD_TILES.{{MOD_ID_UPPER}}_TILE == nil then
    RegisterTileRange("{{MOD_ID_UPPER}}_RANGE", 1000, 1256)

    AddTile(
        "{{MOD_ID_UPPER}}_TILE",
        "LAND",
        {
            noise_texture = "images/{{mod_id}}_noise.tex",
            runsound = "dontstarve/movement/run_dirt",
            walksound = "dontstarve/movement/walk_dirt",
            snowsound = "dontstarve/movement/run_snow",
            mudsound = "dontstarve/movement/run_mud",
        },
        { name = "blocky", noise_texture = "images/{{mod_id}}_noise.tex" },
        { name = "blocky", noise_texture = "images/{{mod_id}}_noise.tex" },
        { name = "blocky", noise_texture = "images/{{mod_id}}_noise.tex" }
    )
end

AddLevelPreInitAny(function(level)
    if level.location ~= "forest" and level.location ~= "cave" then
        return
    end

    level.overrides = CopyTable(level.overrides or {})
    level.overrides["{{mod_id}}_tile_density"] = level.overrides["{{mod_id}}_tile_density"] or "default"
end)

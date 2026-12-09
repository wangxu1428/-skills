local function is_integer(value)
    return type(value) == "number" and value >= 0 and value == math.floor(value)
end

local function shallow_copy(source)
    local result = {}
    for key, value in pairs(source) do
        result[key] = value
    end
    return result
end

local function migrate(data, current_version, migrations)
    if not is_integer(current_version) or type(migrations) ~= "table" then
        return nil, "invalid migration configuration"
    end
    if data == nil then
        data = {}
    elseif type(data) ~= "table" then
        return nil, "saved data is not a table"
    end

    local version = data.schema_version or 0
    if not is_integer(version) then
        return nil, "saved schema version is invalid"
    end
    if version > current_version then
        return nil, "saved schema is newer than this mod"
    end

    local result = shallow_copy(data)
    while version < current_version do
        local migration = migrations[version]
        if type(migration) ~= "function" then
            return nil, "missing migration from schema " .. tostring(version)
        end
        local ok, next_data = pcall(migration, shallow_copy(result))
        if not ok or type(next_data) ~= "table" then
            return nil, "migration failed from schema " .. tostring(version)
        end
        local next_version = version + 1
        if next_data.schema_version ~= next_version then
            return nil, "migration returned an unexpected schema version"
        end
        result = next_data
        version = next_version
    end
    result.schema_version = current_version
    return result
end

local function attach(component, current_version, migrations, save_key, get_data, set_data)
    if type(component) ~= "table" or type(get_data) ~= "function" or type(set_data) ~= "function" then
        return false, "invalid persistence attachment"
    end
    local previous_on_save = component.OnSave
    local previous_on_load = component.OnLoad
    local previous_load_post_pass = component.LoadPostPass

    component.OnSave = function(self, ...)
        local saved, references
        if type(previous_on_save) == "function" then
            saved, references = previous_on_save(self, ...)
        end
        if type(saved) ~= "table" then
            saved = {}
        else
            saved = shallow_copy(saved)
        end
        local payload = get_data(self)
        if type(payload) ~= "table" then
            payload = {}
        else
            payload = shallow_copy(payload)
        end
        payload.schema_version = current_version
        saved[save_key] = payload
        return saved, references
    end

    local function load_payload(self, saved)
        if type(saved) ~= "table" then
            return
        end
        local payload = saved[save_key]
        if payload == nil then
            payload = { schema_version = 0 }
        end
        local migrated = migrate(payload, current_version, migrations)
        if migrated ~= nil then
            set_data(self, migrated)
        end
    end

    component.OnLoad = function(self, saved, ...)
        if type(previous_on_load) == "function" then
            previous_on_load(self, saved, ...)
        end
        load_payload(self, saved)
    end
    component.LoadPostPass = function(self, new_entities, saved, ...)
        if type(previous_load_post_pass) == "function" then
            previous_load_post_pass(self, new_entities, saved, ...)
        end
        load_payload(self, saved)
    end
    return true
end

return { Migrate = migrate, Attach = attach }

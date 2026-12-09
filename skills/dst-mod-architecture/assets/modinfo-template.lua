-- modinfo.lua 运行在无元表裸沙箱中：禁止使用 ipairs/pairs/table.*/math.*/tostring/require
local is_zh = locale == "zh" or locale == "zhr" or locale == "zht"

name = is_zh and "示例原创模组" or "Example Original Mod"
description = is_zh
    and "示例模组描述。请替换为真实功能说明与兼容性提示。"
    or "Example mod description. Replace with real feature notes and compatibility info."
author = "AuthorName"
version = "0.1.0"

forumthread = ""
api_version = 10
dst_compatible = true
dont_starve_compatible = false
reign_of_giants_compatible = false
shipwrecked_compatible = false

-- 安装模型三选一（client_only_mod 与 all_clients_require_mod 互斥）：
-- 1) 全端内容（含 Prefab/资产/netvar/RPC/Action）：client_only_mod = false, all_clients_require_mod = true
-- 2) 纯客户端 UI：client_only_mod = true, all_clients_require_mod = false
-- 3) 纯服务端逻辑：client_only_mod = false, all_clients_require_mod = false
client_only_mod = false
all_clients_require_mod = true

-- 数值越大越先加载；需在其他 Mod 之后修改其内容时设为负值
priority = 0

-- 图标文件须真实存在，否则注释掉以避免启动警告
-- icon_atlas = "modicon.xml"
-- icon = "modicon.tex"

server_filter_tags = {
    "example_mod",
}

-- 可选依赖（client_only_mod 不支持 mod_dependencies）
-- mod_dependencies = {
--     { workshop = "workshop-123456789" },
-- }

local function MakeOption(opt_name, label_en, label_zh, hover_en, hover_zh, options, default_val)
    return {
        name = opt_name,
        label = is_zh and label_zh or label_en,
        hover = is_zh and hover_zh or hover_en,
        options = options,
        default = default_val,
    }
end

configuration_options = {
    MakeOption(
        "feature_enabled",
        "Enable Feature",
        "启用核心功能",
        "Toggle the main mod mechanic.",
        "开关模组核心机制。",
        {
            { description = is_zh and "开启" or "Enabled", data = true },
            { description = is_zh and "关闭" or "Disabled", data = false },
        },
        true
    ),
    MakeOption(
        "cooldown_seconds",
        "Cooldown (Seconds)",
        "冷却时间（秒）",
        "Action cooldown duration.",
        "技能或动作的冷却时长。",
        {
            { description = "5s", data = 5 },
            { description = "10s", data = 10 },
            { description = "20s", data = 20 },
        },
        10
    ),
}

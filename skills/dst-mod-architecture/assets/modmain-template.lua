-- modmain.lua：仅负责声明 PrefabFiles/Assets、读取配置并做顶层注册
-- 避免在此处提前 require("stategraphs/SGwilson") 等游戏核心模块

local rawget = GLOBAL.rawget
local TheNet = GLOBAL.TheNet

-- 1. 集中读取配置，以纯值表向 require 模块传递（避免在模块里依赖 modname）
local MOD_CONFIG = {
    feature_enabled = GetModConfigData("feature_enabled") ~= false,
    cooldown_seconds = GetModConfigData("cooldown_seconds") or 10,
}

-- 2. 声明 Prefab 与静态资源
PrefabFiles = {
    -- "mymod_item",
}

Assets = {
    -- Asset("ATLAS", "images/inventoryimages/mymod_item.xml"),
    -- Asset("IMAGE", "images/inventoryimages/mymod_item.tex"),
}

-- 3. 尽早注册可复制组件（必须在任何挂载它的实体实例化之前执行）
-- AddReplicableComponent("mymod_state")

-- 4. 顶层注册三类 ModRPC（主机、客户端、各分片必须执行完全一致的注册）
-- AddModRPCHandler("mymod", "trigger", function(player, target) ... end)
-- AddClientModRPCHandler("mymod", "notify", function(code) ... end)
-- AddShardModRPCHandler("mymod", "sync", function(shardid, payload) ... end)

-- 5. 通过 modimport 加载需要模组注册 API 的拆分文件（共享本 env）
-- modimport("scripts/mymod_actions.lua")
-- modimport("scripts/mymod_tuning.lua")

-- 6. 优先用玩家专属组件钩子，避免无谓使用 AddPlayerPostInit / AddPrefabPostInitAny
if MOD_CONFIG.feature_enabled then
    AddComponentPostInit("playervision", function(self, inst)
        if not inst:HasTag("player") then
            return
        end
        -- 所有端（SetPristine 前）：标签、netvar 与客户端监听
        inst:AddTag("mymod_player")
    end)

    AddComponentPostInit("playerlightningtarget", function(self, inst)
        if not inst:HasTag("player") then
            return
        end
        -- 仅主机：挂载权威组件（不在此覆盖角色专属最大血量等数值）
        -- inst:AddComponent("mymod_playerdata")
    end)
end

-- 7. 安全探测可选全局或跨 Mod 符号（防 __STRICT 报错）
local has_optional_api = rawget(GLOBAL, "MY_OPTIONAL_GLOBAL") ~= nil
if has_optional_api and not TheNet:IsDedicated() then
    -- 仅在客户端/非专服执行的兼容逻辑
end

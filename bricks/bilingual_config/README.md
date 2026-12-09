# Bilingual configuration brick

This brick adds a `config_language` option and a small translation module. Add translation keys to both locale tables and keep the tables' key sets aligned. `GetModConfigData` may be unset or contain an unsupported value during migration; the module falls back to English and returns a copy so callers cannot mutate shared translations.

After inserting the snippet into `modmain.lua`, use the returned `strings` table where this mod builds its own user-facing text. This option changes this mod's text only; it does not change the game's language or translate strings owned by other mods.

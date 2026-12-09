# Workshop publishing brick

This brick is a release aid; it does not publish or upload anything. Fill in `workshop.config.json` as a draft, then carry the final metadata into your workshop submission and `modinfo.lua`. Keep the public description accurate and disclose compatibility or server requirements. The package exclusions are suggestions to review against your packager; do not exclude files required at runtime.

## Publish checklist

- [ ] Title, description, tags, and compatibility statements are complete and accurate.
- [ ] `modinfo.lua` options, server requirements, and client-only flags match actual behavior.
- [ ] Package includes all runtime Lua files and assets, with no local saves or secrets.
- [ ] Every included asset is original or licensed for redistribution.
- [ ] Strict lint and relevant multiplayer checks pass on the final package.
- [ ] A clean install loads successfully; description and screenshots represent that build.
- [ ] Update/version notes explain behavior changes and any save compatibility impact.

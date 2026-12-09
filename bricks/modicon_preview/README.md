# Mod icon preview brick

This brick has no runtime behavior. Put these fields in the generated `modinfo.lua` and provide matching `modicon.xml` and `modicon.tex` files. The configuration file records the expected asset names, dimensions, and review items. Use art you created or are licensed to distribute.

## Review checklist

- [ ] Texture is exactly 128 × 128 pixels and uses RGBA.
- [ ] Atlas XML includes the `modicon.tex` build and image entries.
- [ ] `icon_atlas` and `icon` in `modinfo.lua` match those asset names.
- [ ] Icon remains clear at small workshop-list size and in grayscale.
- [ ] Artwork is original or licensed for redistribution.
- [ ] The mod loads with the icon assets present; no runtime icon setup is needed.

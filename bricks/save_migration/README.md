# Save migration brick

The helper migrates only the table passed to it. Unversioned data starts at schema `0`; each `migrations[n]` must convert schema `n` to `n + 1` and explicitly return that next `schema_version`. Missing steps, malformed data, and data from a newer schema return `nil, reason` so callers can skip loading it safely.

Use this from a component owned by this mod. Keep the saved keys namespaced by ownership, preserve vanilla save/load callbacks, and decide how to report or recover from the returned error for your feature. Add a migration step whenever the serialized shape changes.

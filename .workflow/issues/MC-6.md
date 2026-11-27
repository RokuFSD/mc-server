---
id: MC-6
title: Game contract: server.properties, JVM flags, pinned plugin list
kind: enhancement
source: .workflow/sources/README.md
depends_on: [MC-1]
status: todo
risk: low
---

## What to build

The server directory holds the game contract as plain files: `server.properties` tuned for four friends (view distance 8, four slots, a world name and difficulty that are deliberate choices rather than generated defaults), Aikar's JVM flags in a separate flags file with a fixed 4 GB heap and AlwaysPreTouch, an accepted EULA so first start is unattended, and a plugin list naming CoreProtect, LuckPerms, EssentialsX, Chunky and spark with a pinned version and download URL for each, so a rebuild of the box produces the same server.

The plugin list is a machine-readable file the later bootstrap can consume, not prose, and no file in this slice is a secret.

## Acceptance criteria

- [ ] The assertion suite proves the game contract: server.properties parses with view-distance 8, four player slots, a server port that is not advertised publicly, and no default/generated admin fields; the flags file carries a fixed 4 GB heap and Aikar's flag set including AlwaysPreTouch; the EULA is accepted; and the plugin list names CoreProtect, LuckPerms, EssentialsX, Chunky and spark each with a pinned version and a download URL for that exact version
      check: python3 scripts/tests/check.py gameconfig
- [ ] The plugin list is machine-readable and complete: every entry resolves to an arm64-compatible Paper jar URL and a version, no entry is a floating 'latest' reference, and the five required plugins are all present exactly once
      check: python3 scripts/tests/check.py gameconfig-plugins

## Notes

Heap: -Xms4G -Xmx4G — a bigger heap means longer GC pauses, not more capacity. view-distance 8 is the cheap TPS win for four players. Pinned plugin versions keep a rebuild reproducible; 'latest' would make the box a different box on every rebuild.

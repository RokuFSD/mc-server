---
id: MC-5
title: First boot: minecraft user, Temurin 25, memory parked
kind: enhancement
source: .workflow/sources/README.md
depends_on: [MC-4]
status: done
risk: medium
---

## What to build

First boot produces a ready Java box with no human in the loop. The cloud-init document creates a dedicated unprivileged `minecraft` user (no shell, no password, owns the server directory), creates the server's working directory, adds the Adoptium apt repository and installs Temurin 25, and aborts the boot with a non-zero exit if `java -version` does not report 25 — a silent Java 21 must break the boot, not the game server an hour later.

It also parks memory at startup with `-XX:+AlwaysPreTouch` so the box never looks idle enough for Oracle to reclaim it, and it is safe to re-run (idempotent commands, no duplicated apt sources).

## Acceptance criteria

- [ ] The cloud-init document is valid YAML and its content proves first boot: Adoptium apt repository and a Java 25 package installed before the server starts, a dedicated unprivileged `minecraft` user, the paper working directory created and owned by it, a check that `java -version` reports 25 that fails the boot loudly otherwise, and the memory-parking JVM flag present
      check: python3 scripts/tests/check.py bootstrap
- [ ] The instance boots with exactly that document: the cloud-init file referenced by the instance is the one in the repository (no second copy to drift), and `make check` reports the bootstrap group as one of its steps
      check: python3 scripts/tests/check.py bootstrap-wiring

## Notes

Two Oracle traps the bootstrap must not re-open: idle reclamation (a box that looks idle for 7 days is deleted) and Java version drift (Minecraft/Paper require Java 25, so a silent 21 install must break the boot instead of the server).

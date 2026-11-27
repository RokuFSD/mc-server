---
id: MC-7
title: Self-restarting Paper service and idle-guard unit
kind: enhancement
source: .workflow/sources/README.md
depends_on: [MC-5, MC-6]
status: todo
risk: medium
---

## What to build

The server survives on its own. A `paper` system service runs the Paper jar as the unprivileged minecraft user from the server working directory using the flags file for its JVM options, restarts on any exit including a crash, gives the JVM enough time to save before systemd escalates to a kill, and starts at boot. A second service keeps the box out of Oracle's idle-reclaim net by holding one CPU busy at `nice -n 19` without ever chasing interactivity, and restarts itself too.

First boot installs the server files and both unit files and enables and starts them, so the sequence box-created → server-online has no manual step; re-running the bootstrap never duplicates or breaks an enabled unit.

## Acceptance criteria

- [ ] The assertion suite proves the units parse and behave as designed: the Paper service runs as the minecraft user from the server working directory with the flags file as its environment, uses Restart=always with a delay, is ordered after the network is up, and is enabled at boot; the idle-guard service runs a nice -19 CPU holder that also restarts itself; both unit files and the server files are installed by cloud-init
      check: python3 scripts/tests/check.py units
- [ ] Unit files use only directives valid in a systemd unit (no supervisor-style or shell syntax) and reference only paths that the bootstrap creates, so a unit cannot fail because a directory or binary it names is missing
      check: python3 scripts/tests/check.py units-lint

## Notes

Both units must be idempotently enabled by cloud-init so a reboot or a re-run never leaves the server down. The idle-guard is the second layer against Oracle's reclaim rule, which needs CPU pressure AND low network AND low memory simultaneously — AlwaysPreTouch alone already breaks the AND, so the burner is belt and braces and must stay cheap (nice -19).

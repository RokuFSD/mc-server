---
id: MC-8
title: Deploy path: rsync over tailnet plus restart
kind: enhancement
source: .workflow/sources/README.md
depends_on: [MC-7]
status: todo
risk: medium
---

## What to build

Configuration changes reach the box without rebuilding it. `make deploy` runs one script that copies the server directory to the box's server working directory over the tailnet address configured for the project and restarts the game service, reporting what changed and the resulting service state.

The script is safe to run repeatedly: it replaces configuration and plugin definitions, never deletes the world or player data, refuses to run when the target host is unset or unreachable (one readable message naming the missing input), and supports `DRY_RUN=1`, which prints the exact rsync, ssh and restart commands it would execute and touches nothing.

## Acceptance criteria

- [ ] The deployment script is syntactically valid shell
      check: bash -n scripts/deploy.sh
- [ ] With DRY_RUN=1 the script prints the exact rsync, ssh and restart commands it would run, exits 0, touches no remote host, and the printed commands copy the server directory to the box over the tailnet address and restart the game service — with no world-deleting or config-overwriting command in the dry run
      check: python3 scripts/tests/check.py deploy
- [ ] The script refuses to run when no target host is configured or the host does not answer, exiting nonzero with a message naming what is missing, and it never needs the OCI API or a reboot to apply a config change
      check: python3 scripts/tests/check.py deploy-guards

## Notes

Deployment is rsync plus restart over the tailnet — deliberately not Ansible for one host. The world directory must never be a delete target; a config push replaces configuration files only.

# mc-server

A Paper server, defined entirely as code: `tofu apply` recreates the
box, its firewall and its boot software from nothing; `make deploy` pushes game config without a
rebuild. Day-to-day operation lives in **[docs/RUNBOOK.md](docs/RUNBOOK.md)**.

Constraints that shaped every decision: price first (free tier or nothing), upgradable without a
rebuild, vanilla + plugins now and **Fabric** later (never a hybrid loader), and months of
unattended running with no human in the loop.

## Decisions

### Infrastructure

| Decision | Value | Reason |
|---|---|---|
| Provider | Oracle Cloud Always Free allowances on a **Pay-As-You-Go** tenancy | 2 OCPU / 12 GB ARM at $0; PAYG also ends idle reclamation |
| Region | `sa-saopaulo-1` (fallback `sa-vinhedo-1`) | ~30 ms from Buenos Aires; home region is permanent |
| Shape | `VM.Standard.A1.Flex`, 2 OCPU / 12 GB, arm64 | 3x what 4 players need |
| Boot volume | 100 GB | inside the 200 GB free block-storage allowance |
| Public IP | Reserved | survives stop/start and resize; an unattached one bills |
| Hard limits | never exceed 2 OCPU / 12 GB, never change region | above that Oracle bills ~$7/OCPU/mo |
| Monthly cost | **$0/month** — Pay-As-You-Go tenancy inside Always Free allowances | $1 budget alert as the tripwire |

### Software

| Decision | Value | Reason |
|---|---|---|
| OS | Ubuntu 26.04 LTS arm64 | supported cloud-init image |
| JDK | Eclipse Temurin 25 (Adoptium apt repo) | Paper 26.x requires Java 25 |
| Server | **Paper 26.1.2**, build 74 | 26.3 costs a supported EssentialsX (verified by probe, not metadata) |
| Heap | `-Xms4G -Xmx4G`, Aikar's flags | fixed heap = no resize pauses; more heap buys longer GC pauses, not capacity |
| Plugins | CoreProtect, LuckPerms, EssentialsX, Chunky, LuckTAB, Sleep, DiscordSRV | rollback, permissions, basics, pregeneration; spark ships inside Paper; LuckTAB colors and sorts the tab list and chat from the LuckPerms groups the box already manages (its sidebar stays off: no permanent HUD), actively maintained for Paper 26.1.2; Sleep is the maintained multi-player sleep plugin for Paper 26.1.2, so the night advances once the sleeping threshold is met and nobody waits on the one AFK player in a bed; DiscordSRV bridges in-game chat to the friends' Discord server, verified for Paper 26.1.2 — chat only: voice is friends joining a Discord call, positional in-game voice waits for the Fabric migration |
| World | pregenerated with Chunky before the first player | unexplored chunks are the #1 lag source |
| Distances | `view-distance=16`, `simulation-distance=8` | sight is cheap; ticked chunks are not |
| Hygiene | nightly Paper restart at 06:00 ART | a fresh JVM clears heap creep before anyone is online |
| Mods later | Fabric, never a hybrid loader | worlds are portable; hybrids break on every version |
| Backups | none (accepted) | manual world copy before version bumps, per the runbook |

### Access — one public port, everything else invisible

- **Players** connect to `<public-ip>:25575` from anywhere; the gate is the whitelist (exactly
  four names) plus `online-mode`.
- **The operator** reaches nothing public: sshd over the tailnet with the operator key. The
  bootstrap creates the `ubuntu` user itself — this cloud-init suppresses the image default user,
  and Tailscale SSH denies users that do not exist, the loud lesson that shaped this design.

## Oracle traps, closed

1. **Idle reclamation** applies to Always Free tenancies only; the plan is PAYG, so no
   CPU-holding loop ships.
2. **Out of host capacity** in São Paulo: `make apply` retries in a loop, with a documented
   1 OCPU / 6 GB fallback.

## Tooling

OpenTofu (instance, network, firewall), cloud-init (first boot — no config-management daemon),
`make` targets (`login | plan | apply | deploy | ssh | console | destroy`), rsync+ssh as the
deploy path, python3+PyYAML for `make check`. Deliberately absent: Ansible, Docker, Kubernetes,
secrets tooling — a one-box setup earns none of them, and no secret is ever committed: `make
login` mints an hourly browser token, static inputs live in a git-ignored `.env` copied from
`.env.example`.

`make check` needs PyYAML (`python3 -m pip install -r scripts/tests/requirements.txt`) and runs
offline. `CHECK_NETWORK=1 python3 scripts/tests/check.py compat` re-verifies every pin against
upstream — run it when bumping Paper or a plugin.

## Layout

```
infra/     OpenTofu: network + firewall, instance, cloud-init render
server/    what runs on the box: properties, flags, units, pinned artifacts
scripts/   deploy.sh (rsync + restart), apply-retry.sh (capacity loop), tests/check.py
Makefile   login | plan | apply | deploy | ssh | console | destroy
```

`infra/` owns the box; `server/` owns what runs on it, rendered into cloud-init on first boot and
pushed by `scripts/deploy.sh` afterwards — same files in both paths, so no drift.

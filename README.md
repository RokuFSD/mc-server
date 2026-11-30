# mc-server

Minecraft Java server for ~4 friends in Argentina, defined entirely as code: infrastructure and
server configuration in one repo.

## Goal

A persistent, restart-proof Paper server reachable from Buenos Aires at ~30 ms, running 24/7 at
**$0/month**, where the box, its firewall, its boot software and the game config all come from this
repository — `tofu apply` recreates it from nothing.

Day-to-day operation is in **[docs/RUNBOOK.md](docs/RUNBOOK.md)**: first apply, deploy, server
console, pregeneration, whitelist, and the documented exit.

Constraints that shaped every decision:

- **Price first.** 4 players, no revenue, so hosting is free tier or nothing.
- **Upgradable.** The instance can grow without a rebuild, and there is a documented exit.
- **Vanilla + plugins now, mods later.** No lock-in to a hybrid loader.
- **Low maintenance.** Self-restarting, self-protecting, no human in the loop for months.

## Decisions

### Infrastructure

| Decision | Value | Reason |
|---|---|---|
| Provider | Oracle Cloud **Always Free** | 2 OCPU / 12 GB ARM, $0 forever |
| Region | `sa-saopaulo-1` (fallback `sa-vinhedo-1`) | ~30 ms from Buenos Aires; **home region is permanent** |
| Shape | `VM.Standard.A1.Flex`, 2 OCPU / 12 GB, arm64 | 3x what 4 players need; no resizing needed |
| Boot volume | 100 GB (min 47) | 200 GB free allowance, room for worlds |
| Public IP | Reserved | Survives stop/start and resize |
| Access | **Tailscale only**, no public port | No scanners, no DDoS, no whitelist babysitting |
| Capacity | **Hunter**: free `VM.Standard.E2.1.Micro` retries the launch 24/7 with instance-principal auth | A1 slots open for minutes and are sniped by bots; awake-only retries lose |
| Hard limits | never exceed 2 OCPU / 12 GB, never change region | Above that Oracle bills ~$7/OCPU/mo |
| Exit | Vultr São Paulo ~$30/mo, in-place resize | Cheaper than Oracle PAYG (~$55/mo for 4/24) |
| Monthly cost | **$0** | |

### Software

| Decision | Value | Reason |
|---|---|---|
| OS | Ubuntu 26.04 LTS arm64 (24.04 fallback) | Supported cloud-init image, arm64 |
| JDK | Eclipse Temurin **25** (Adoptium apt repo) | Minecraft 26.x and Paper 26.x require Java 25 |
| Server | **Paper 26.1.2**, build 74 | Probed locally: 26.1.2 starts with every plugin enabled and no version complaint. On 26.3, EssentialsX logs "You are running an unsupported server version", so the newer build costs a supported plugin |
| Heap | `-Xms4G -Xmx4G`, Aikar's flags | Bigger heap = longer GC pauses, not more capacity |
| Plugins | CoreProtect, LuckPerms, EssentialsX, Chunky | Grief rollback, permissions, basics, pregeneration. spark is not pinned: Paper bundles it (verified in a local probe) |
| World | Pregenerated (Chunky) before first player | Unexplored chunks are the #1 lag source |
| `view-distance` | 8 | Cheap TPS win for 4 players |
| Mods later | **Fabric**, never hybrid (Arclight/Mohist) | Worlds are portable; hybrids break on every new version |
| Backups | none (accepted) | `cp -r world world.bak` before version bumps only |

### Two Oracle traps, closed

1. **Idle reclamation** (7 days with CPU p95 < 20% *and* network < 20% *and* memory < 20%) deletes the
   instance. `-XX:+AlwaysPreTouch` parks memory at ~35%. The `idle-guard.service` busy loop keeps CPU
   high as a second layer. Either one alone breaks the AND.
2. **"Out of host capacity"** in São Paulo. Retried by looping `tofu apply`; fallback to
   1 OCPU / 6 GB, which is still 50% more than Minecraft needs.

## Tooling

| Tool | Version | Role | Why this one |
|---|---|---|---|
| **OpenTofu** | 1.13.x | Instance, network, firewall, reserved IP | Drop-in Terraform compatibility, MPL-2.0 (Terraform moved to BUSL) |
| **terraform-provider-oci** | ~> 9.12 | OCI API | Official Oracle provider, current release |
| **cloud-init** | built into Ubuntu image | First-boot bootstrap | No config-management daemon to install, audit or maintain |
| `make` | system | `plan` / `apply` / `deploy` / `ssh` / `console` | One-liners, no task runner dependency |
| `oci` CLI | current | `oci setup config`, manual inspection | Official |
| `rsync` + ssh | system | `make deploy`: push config + units and restart | Replaces Ansible for a single box; needs passwordless sudo on the box |
| python3 + PyYAML | system | Runs `make check` | Parses the cloud-init document instead of regex-matching it |

`make check` needs PyYAML: `python3 -m pip install -r scripts/tests/requirements.txt`.

The gate is offline. `CHECK_NETWORK=1 python3 scripts/tests/check.py compat` re-downloads every
pinned artifact (~60 MB), compares its sha256, and asks Modrinth whether the pinned plugins still
declare the pinned Minecraft version — run it when bumping Paper or a plugin.

Compatibility is checked twice: the `compat` group compares the pins with upstream metadata, and
first boot waits for Paper to report `Done (` and fails loudly if a plugin never enabled — metadata
is advisory, the running server is the proof.

**Deliberately not used:** Ansible (a one-host setup does not earn an inventory and a playbook),
Docker (another layer to debug for one process), Kubernetes (obviously), Sops/Vault (no secrets are
committed — and there is no permanent OCI credential to store: `make login` mints a short-lived
browser-session token).

Secrets never enter the repo: the session profile `make login` writes to `~/.oci/config` is
ephemeral and expires within the hour; the static inputs (OCIDs, Tailscale key, deploy host) live
in a git-ignored `.env` copied from `.env.example`, which the Makefile loads into every target.

## Layout

```
infra/     OpenTofu: provider, network + firewall, instance, capacity hunter, cloud-init render
server/    what runs on the box: server.properties, aikar-flags.txt, systemd units, pins
scripts/   deploy.sh (rsync + restart), apply-retry.sh (capacity loop)
Makefile   login | plan | apply | deploy | ssh | console | destroy
```

`infra/` owns the box. `server/` owns what runs on it; it is rendered into cloud-init on first boot
and pushed with `scripts/deploy.sh` afterwards. Same files in both paths, so no drift.

## Running the infrastructure module

- `make plan` initialises the module with `tofu init` and shows the plan.
- Authentication uses the operator's `~/.oci/config`; no API credentials are committed.
- Static inputs (`TF_VAR_tenancy_ocid`, `TF_VAR_tailscale_authkey`, optional
  `TF_VAR_compartment_ocid`, `DEPLOY_HOST`) live in a git-ignored `.env` loaded by the Makefile,
  so no target prompts or needs shell exports.
- A free x86 micro (`mc-box-hunter`) launches the ARM box the moment capacity appears,
  authenticated as an instance principal; the runbook documents the import of the captured box.
- The default region is `sa-saopaulo-1`; use `sa-vinhedo-1` as the fallback if São Paulo is out of capacity.

## Deploying configuration changes

After first boot, push changes in `server/` to the box without rebuilding it:

```bash
make deploy DEPLOY_HOST=mc-box.tailnet.ts.net
```

Inputs:

- `DEPLOY_HOST` (required): tailnet address of the box.
- `DEPLOY_USER` (optional): ssh user; defaults to `ubuntu`, the instance image's user.
- `SERVICE` (optional): unit to restart; defaults to `paper.service`.
- `DRY_RUN=1`: print the exact ssh and rsync commands without touching the remote host.

`make ssh DEPLOY_HOST=...` opens a shell instead, and `make console` attaches to the Paper console
the unit runs inside `screen`; none of the three overlap. There is no SSH key and no open port: the
box joins the tailnet on first boot (`TF_VAR_tailscale_authkey`), and Tailscale SSH authenticates
tailnet members by identity.

What a deploy does, in order: check the host answers, check it offers passwordless `sudo -n`,
rsync the runtime files to the unit's own `WorkingDirectory` as `minecraft:minecraft`, rsync the
unit files to `/etc/systemd/system` as `root:root`, `daemon-reload`, restart, then print the
resulting unit state. There is no second copy of the box path to drift: it is read from
`server/paper.service`. A failed restart still prints the changed files and the unit state before
exiting nonzero. It never deletes the world or player data; rsync runs without `--delete` and
excludes `cloud-init.yaml`, which only the first boot consumes.

## Non-goals

- Backups and disaster recovery (accepted risk, revisit if the world starts to matter).
- Public `25565`, DDoS protection, proxy (Velocity) — the tailnet is the perimeter.
- Multi-node, autoscaling, monitoring stack.
- Bedrock cross-play (Geyser) — add only if a friend asks.

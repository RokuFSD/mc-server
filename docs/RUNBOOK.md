# Operator runbook: from empty repo to four friends playing

This runbook takes a human from an empty clone of this repository to a running
Minecraft Paper server with exactly four whitelisted friends. It also covers
the day-two commands and the honest risks accepted by this cheap plan.

Every step names the exact command or the exact console screen it expects. The
box has no public SSH port: it joins your tailnet on first boot and is reachable
only there, so the one-time Tailscale setup below is not optional.

# Prerequisites

Do these once, outside the repository, on the machine that will run `make apply`.

## Log in to OCI with `make login`

The infrastructure is applied with a short-lived browser session, so no
permanent API signing key is ever created in the OCI console or stored on
this machine. The token the CLI writes expires within 60 minutes, and the
provider renews it mid-run; an expired one just means logging in again.

1. Install the OCI CLI once:

```bash
pipx install oci-cli
```

2. Log in from the repository root:

```bash
make login
```

`oci session authenticate` prompts for a region — pick `sa-saopaulo-1` —
opens a browser where you sign in with your console identity, then asks for
a profile name: enter **`mc-session`**, the name the `config_file_profile`
variable defaults to. The CLI writes that profile, an ephemeral key pair and
a security token to `~/.oci/config`, and `make login` finishes by verifying
the session actually works. Nothing secret enters this repository.

3. While the session is valid (up to 60 minutes), run `make plan`. The first
real apply waits until after **The PAYG upgrade** below: the upgrade is the
prerequisite that makes it win capacity on the first try. When tofu reports
an expired token, run `make login` again — that is the entire re-authentication
ceremony.

## The PAYG upgrade

Three one-time actions in the OCI Console, done after the login above and
before the first `make apply`. They are operator actions, not code — nothing
in this repository performs them — and they are written here so they are
followable without asking anyone.

### Upgrade the tenancy to Pay-As-You-Go

The first apply works best on a Pay-As-You-Go tenancy: a PAYG tenancy gets
launch priority in the region, so the capacity-retry loop in `make apply`
no longer has to win a lottery against every free-tier tenant.

1. Sign in to the **OCI Console** with the same console identity you used for
   `make login`.
2. Open the navigation menu and go to **Billing & Cost Management →
   Subscription** (some consoles label it **Upgrade**). Oracle also emails
   Always Free tenancies an upgrade invitation with a direct link; either
   path works.
3. Click the upgrade button — the console names it something like
   **Upgrade to Pay-As-You-Go**.
4. **Read the console's fine print about reversibility before you click.**
   It states whether and how the upgrade can be undone. Do not skip it; the
   click is the one moment that fine print matters.

**The Always Free allowance survives the upgrade.** Pay-As-You-Go is a
billing relationship, not a new set of limits: the free ARM compute, memory
and block-storage allowances keep working exactly as before, and a resource
inside the allowance keeps billing $0.

### Create the $1 budget tripwire

**OCI has no hard spending cap.** Nothing in the platform stops spending at
a limit — budget alerts are **email only**, and they are the only tripwire
this plan has. So create the budget before the first apply, not after the
first surprise.

1. In the console, go to **Billing & Cost Management → Budgets** and click
   **Create Budget**.
2. Scope it to the **root compartment** — the same compartment the box, VCN
   and subnet are created in — so nothing this plan builds can bill outside
   its sight.
3. Name it anything (for example `mc-tripwire`), set the amount to **$1**
   with a **monthly** processing period.
4. Add three alert rules, each with your own email address as the recipient:
   - **50% actual** — spending passed $0.50.
   - **100% actual** — spending passed $1.00.
   - **100% forecast** — the forecast says the month will end above $1.00.
5. Save the budget and confirm all three rules are listed.

Any of the three emails landing means something left the Always Free
allowance — the arithmetic below says exactly what that something can be.

### Withdraw the capacity support request

If an earlier window filed an Oracle **support request** asking for
out-of-capacity relief (a case asking Oracle for A1 capacity in the region),
**withdraw it now** — the PAYG upgrade makes it **obsolete**: a PAYG tenancy
gets launch priority, and the capacity retry in `make apply` handles the
rest. In the console, open **Support → Support Cases**, choose the case,
and pick **Withdraw case**. If you never filed one, there is nothing to do.

### The allowance arithmetic: why this exact box bills $0/month

The honesty behind the $0 claim, per month, on the Pay-As-You-Go tenancy:

- **Compute:** the box runs 2 OCPU continuously — 2 OCPU × 730 hours =
  **1,460 of the 1,500 free OCPU-hours**, nearly all of them: the allowance
  is exactly 2 OCPU running continuously.
- **Memory:** 12 GB continuously — 12 GB × 730 hours = **8,760 of the 9,000
  free GB-hours**, nearly all of them, because the allowance covers exactly
  12 GB running continuously.
- **Block storage:** the **100 GB** boot volume sits inside the **200 GB
  free block-storage allowance**.

Every number sits under its ceiling, so a box built exactly by this
repository bills **$0/month**. The ceilings are also enforced in code:
`infra/variables.tf` rejects any plan above 2 OCPU, 12 GB or 200 GB, so the
arithmetic cannot be broken by a typo either.

### The one silent billing risk: the reserved public IP

An **unattached reserved public IP bills a few dollars a month** — Always
Free does not cover a reserved IP that is attached to nothing. A destroyed
box must therefore take its reserved IP with it. This repository does that
for you: the reserved public IP is an OpenTofu resource, so `make destroy`
removes it together with the box. The risk is manual teardown — if you ever
delete the instance in the console by hand, delete its reserved public IP
in the same sitting, or it will bill silently every month afterwards.

## Create the Tailscale auth key

The box joins your tailnet by itself on first boot, using this key.

1. Open the **Tailscale admin console**.
2. Go to **Settings → Keys** and click **Generate auth key**.
3. Set **Reusable** off and **Ephemeral** off, give it the longest expiry
   offered (up to 90 days), and copy the `tskey-auth-...` value.

Reusable off because the key is single-use: it is also stored in the OpenTofu
state, and a second box should need a second key. Ephemeral off because an
ephemeral node is removed from the tailnet when it goes offline, and a stopped
instance would then be unreachable for good. The long expiry matters because
a region with scarce capacity can delay the box's first boot — and with it
the moment the key is consumed — for weeks; once used, it is dead weight and
a rebuild wants a fresh one.

## Allow Tailscale SSH

There is no SSH key and no open port 22: you log in as your tailnet identity.
Without the rule below the box answers nothing.

1. Open the **Tailscale admin console → Access controls**.
2. Add this to the policy file and click **Save**:

```json
"ssh": [
  { "action": "accept", "src": ["autogroup:member"], "users": ["autogroup:nonroot"] }
]
```

## Fill in .env (once)

The Makefile loads a git-ignored `.env` at the repository root into every
target, so tofu never prompts, `make apply` needs no shell preparation, and
nothing secret can be committed. Copy the template and fill it in:

```bash
cp .env.example .env
```

The four lines it holds, and where each value comes from:

- **`TF_VAR_tenancy_ocid`** — the profile `make login` wrote:
  `grep tenancy ~/.oci/config`.
- **`TF_VAR_tailscale_authkey`** — the key from the section above. It is
  consumed only on the box's **first boot**; later applies ignore it, so it
  only needs to be fresh when the instance is created from nothing.
- **`TF_VAR_compartment_ocid`** — optional, leave commented out. The
  instance then lands in the tenancy's **root compartment**, the same
  folder the VCN and subnet are created in, so box and network stay
  together. Set it to a named compartment's OCID (OCI console,
  **Identity → Compartments**) only if you ever split the tenancy into
  folders for permission boundaries.
- **`DEPLOY_HOST`** — only known after the first apply names the box on the
  tailnet. Fill it in afterwards; until it is set, `make deploy`, `make ssh`
  and `make console` refuse to run, which is the intended guard.

The first two match the `tenancy_ocid` and `tailscale_authkey` variables in
`infra/variables.tf`, which have no defaults: an apply without them refuses
to run rather than building a box nobody can reach.

# First apply

```bash
make apply
```

`make apply` runs `bash scripts/apply-retry.sh`, which wraps `tofu apply` in a
capacity-retry loop.

## What to do while the capacity retry loops

The script prints lines like:

```text
attempt 1/6: VM.Standard.A1.Flex 2 OCPU / 12 GB in availability domain index 0
```

If Oracle reports **Out of host capacity**, the script waits up to 60 seconds
and retries. It tries the full 2 OCPU / 12 GB shape for the first 3 attempts,
then falls back to 1 OCPU / 6 GB for the remaining attempts. Capacity is
tightest in the first availability domain, so it also rotates the AD on
every attempt (AD 1 → AD 2 → AD 3): capacity is tracked per AD, and an empty
one does not sink the hour. The whole loop has a 3600-second budget.

**Do not cancel the command.** Leave the terminal open. The loop stops
immediately on any non-capacity error (for example an authentication failure),
but capacity errors are expected and retried.

When an attempt succeeds you will see:

```text
success: VM.Standard.A1.Flex 2 OCPU / 12 GB in availability domain index 1
```

(or the fallback shape). The winning availability domain is then pinned in
`infra/terraform.tfvars` — a git-ignored file the retry script writes — so
later applies stay on the same AD instead of replacing the instance. That
means the VCN, subnet, internet gateway,
instance, reserved public IP and closed security list exist in OCI. The box
boots, joins the tailnet and installs
Java, Paper and the plugins on its own; give it about five minutes.

If the capacity loop gives up (exit nonzero), nothing needs fixing: the
network built so far is already recorded in state, and you simply run
`make apply` again in a later window — the loop re-enters the same
rotation from scratch. `make plan` is always safe.

# Public identity

Two addresses exist, and only one of them is for people.

The reserved public IP is for the OCI console side (serial console, boot
diagnostics). Read it with:

```bash
tofu -chdir=infra output -raw public_ip
```

The tailnet name is the real identity for players and operators. Find it in the
**Tailscale admin console → Machines** screen: the new node is `mc-box` and the
DNS name next to it is the one to use:

```text
mc-box.<your-tailnet>.ts.net
```

Players connect with:

```text
mc-box.<your-tailnet>.ts.net:25575
```

The port `25575` matches `server-port` in `server/server.properties`.

# Deploy

The deploy target is the tailnet name from the previous step, and the login user
is the Ubuntu image's own `ubuntu` user, which `scripts/deploy.sh` uses by
default. `DEPLOY_HOST` is in your `.env`, so:

```bash
make deploy
```

`make deploy` runs `scripts/deploy.sh`: it checks the host answers, checks
passwordless `sudo -n`, copies `server/` to `/opt/minecraft/paper`, installs the
systemd units to `/etc/systemd/system`, reloads systemd and restarts
`paper.service`.

## How you know the deploy finished

The last block of output is:

```text
--- service state ---
   Active: active (running)
```

If you see `Active: active (running)`, the deploy succeeded and the server is
up. If the state is `failed`, read the logs before trying again.

# The server console

Every Paper command below is typed at the server console. One command opens
it (`DEPLOY_HOST` comes from your `.env`):

```bash
make console
```

`make console` attaches to the `mc` screen session the unit runs the server in.
You get the server's own output and a `>` prompt where you type Paper commands.
`Ctrl-a` then `d` detaches and leaves the server running.

# Overnight Chunky pregeneration

Before the first player joins, pregenerate the world so the first session is not
spent loading chunks. The box has the Chunky plugin installed.

1. Open the console with `make console`.
2. Set the world and radius, then start, at the `>` prompt:

```text
chunky world hearth
chunky radius 1000
chunky start
```

The radius is `1000` blocks: a 2000×2000 block area around spawn, about 16k
chunks. That covers everything four friends will reach for weeks, and it is the
one job that must finish before a player wanders into raw, ungenerated terrain
and drags the whole server down.

3. Leave it running. A few hours on 2 OCPU is enough; you do not have to watch it.
4. Check it without stopping it:

```text
chunky progress
```

While it runs, this prints a line like `Task running for hearth. Processed: 3180
chunks (20%), ETA: 3:12:40, Rate: 11 cps, ...`. When the job is done the console
prints `Task finished for hearth. Processed: 15625 chunks (100%), Total time:
...` and `chunky progress` no longer reports the task. That message is the proof;
nothing else is needed.

**Never type `chunky cancel` to check progress.** It deletes the task: if the job
is still running you lose the remaining work and the first players get
chunk-generation lag. Only use it to abort on purpose, and note that a cancelled
task can only be resumed with `chunky continue`.

# Whitelist

The server accepts exactly four players. In a console from `make console`, run
one line per friend:

```text
whitelist add Alice
whitelist add Bob
whitelist add Carol
whitelist add Dan
```

Then turn the whitelist on and confirm the list:

```text
whitelist on
whitelist list
```

`whitelist list` must show exactly four names. If it shows more or fewer, remove
or add names until it shows four; `max-players=4` in `server/server.properties`
is the backstop, not the plan.

# Day-two operations

Each command below is a single remote command; `make ssh` gives an interactive
shell on the box if you prefer to run several at once.

## Check status

```bash
ssh ubuntu@mc-box.<your-tailnet>.ts.net sudo systemctl status paper.service
```

## Follow logs

```bash
ssh ubuntu@mc-box.<your-tailnet>.ts.net sudo journalctl -u paper.service -f
```

## Start the server

```bash
ssh ubuntu@mc-box.<your-tailnet>.ts.net sudo systemctl start paper.service
```

## Stop the server

```bash
ssh ubuntu@mc-box.<your-tailnet>.ts.net sudo systemctl stop paper.service
```

## Restart the server

```bash
ssh ubuntu@mc-box.<your-tailnet>.ts.net sudo systemctl restart paper.service
```

A stop closes the console session; `make console` opens a fresh one after the
next start or restart.

## Push a config change

1. Edit the file you want to change under `server/` (for example
   `server/server.properties`).
2. Run `make deploy`.

The deploy copies the changed files, reloads systemd, and restarts the service.

# Accepted risks

This plan is designed to stay inside OCI Always Free limits. That means three
risks are accepted, not solved.

## No automated backups

There are no automated backups. Before you bump the Paper version or change a
plugin pin, copy the world by hand, with the server stopped: copying a running
world gives you a torn snapshot that may not open.

```bash
ssh ubuntu@mc-box.<your-tailnet>.ts.net sudo systemctl stop paper.service
ssh ubuntu@mc-box.<your-tailnet>.ts.net sudo cp -r /opt/minecraft/paper/hearth /opt/minecraft/paper/hearth.bak
ssh ubuntu@mc-box.<your-tailnet>.ts.net sudo systemctl start paper.service
```

The world is `hearth` (`level-name` in `server/server.properties`) under
`/opt/minecraft/paper`. That copy is the only backup mechanism; if the world is
corrupted and you did not make one, it is gone.

## Idle-reclamation guard

The idle-reclamation guard is the `idle-guard.service` unit. It runs a
low-priority busy loop so OCI does not reclaim the Always Free instance for
being idle. The unit runs:

```bash
nice -n 19 python3 -c "while True: pass"
```
with `Restart=always`. Do not disable this unit. If you do, OCI may terminate
or reclaim the idle instance.

## Permanent home region

The tenancy home region and the default `sa-saopaulo-1` region are permanent
choices. You cannot move the Always Free resources to another region without
recreating them.

# Documented exit

The plan above is intended to cost $0 forever while OCI Always Free capacity is
available. If that stops being true, the documented exit is a paid Vultr VM in
São Paulo.

## Trigger

Move to Vultr São Paulo only if:

- OCI `sa-saopaulo-1` has no Always Free ARM capacity for several weeks, and
  the retry loop in `scripts/apply-retry.sh` cannot create the box; or
- you consistently need more than four players or more than 12 GB of RAM and
  the Always Free shape is no longer enough.

## Approximate price

A comparable small VM in Vultr São Paulo costs roughly **$10–25 USD per month**
at the time of writing. Check Vultr's current pricing before deciding.

## Which steps would change

- **Prerequisites:** you create a Vultr API key instead of the OCI browser
  login, and
  you point Terraform at the Vultr provider instead of OCI. The Tailscale auth
  key and the Access controls rule stay exactly as they are.
- **First apply:** there is no capacity-retry loop; Vultr usually has stock.
  You run `tofu apply` directly or use Vultr's console.
- **Public identity:** Vultr assigns a public IP; Tailscale remains the
  perimeter, so the connect address stays a tailnet name.
- **In-place resize:** if you need more RAM or CPU later, open the Vultr
  console, choose the instance, click **Resize**, pick a larger plan, and
  reboot. The world files stay in place.
- **Accepted risks:** the same risks apply; Vultr does not add automated
  backups unless you buy them, so the stop-copy-start routine above remains the
  only backup.

# Operator runbook: from empty repo to four friends playing

This runbook takes a human from an empty clone of this repository to a running
Minecraft Paper server with exactly four whitelisted friends. It also covers
the day-two commands and the honest risks accepted by this cheap plan.

Each step names the exact command or the exact console screen it expects. Do
not skip the one-time setup outside the repository: the box cannot authenticate
or be reached without it.

# Prerequisites

Do these once, outside the repository, on the machine that will run `make apply`.

## Create an OCI API key

1. Open the OCI console and sign in.
2. Go to **Identity → Users → your operator user → API keys**.
3. Click **Add API key**.
4. Choose **Generate API key pair**, download the private key, and copy the
   fingerprint shown on the **Configuration file preview** screen.
5. On your local machine, create or edit `~/.oci/config`:

```ini
[DEFAULT]
user=<your user OCID>
fingerprint=<the fingerprint from the API keys screen>
key_file=<absolute path to the downloaded private key>
tenancy=<your tenancy OCID>
region=sa-saopaulo-1
```

The default profile name is `DEFAULT`; the infrastructure reads it from the
`config_file_profile` variable.

## Export the required OCI inputs

The OpenTofu module needs the tenancy and compartment OCIDs as environment
variables. In the same shell you will run `make` from:

```bash
export TF_VAR_tenancy_ocid="<your tenancy OCID>"
export TF_VAR_compartment_ocid="<the compartment OCID where the instance lives>"
```

These match the `tenancy_ocid` and `compartment_ocid` variables in
`infra/variables.tf`, which have no defaults.

## Create a Tailscale auth key

1. Open the **Tailscale admin console**.
2. Go to **Settings → Keys**.
3. Click **Generate auth key**.
4. Make it **Reusable** and **Ephemeral**, tag it (for example `tag:server`),
   and copy the key string.
5. On your local machine, export it so you can paste it securely when you join
   the box to the tailnet:

```bash
export TS_AUTHKEY="tskey-auth-..."
```

## Join the tailnet

The box itself must be a Tailscale node. After the first boot you will SSH to
the reserved public IP and run:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up --authkey "$TS_AUTHKEY"
```

Once joined, the box is reachable on your tailnet. The deploy script and the
players use that tailnet address, not the public IP.

# First apply

Run the infrastructure creation:

```bash
make apply
```

`make apply` runs `bash scripts/apply-retry.sh`, which wraps `tofu apply` in a
capacity-retry loop.

## What to do while the capacity retry loops

The script prints lines like:

```text
attempt 1/6: VM.Standard.A1.Flex 2 OCPU / 12 GB
```

If Oracle reports **Out of host capacity**, the script waits up to 60 seconds
and retries. It tries the full 2 OCPU / 12 GB shape for the first 3 attempts,
then falls back to 1 OCPU / 6 GB for the remaining attempts. The whole loop has
a 3600-second budget.

**Do not cancel the command.** Leave the terminal open. The loop stops
immediately on any non-capacity error (for example an authentication failure),
but capacity errors are expected and retried.

When an attempt succeeds you will see:

```text
success: VM.Standard.A1.Flex 2 OCPU / 12 GB
```

(or the fallback shape). That means the instance, reserved public IP, and
security list exist in OCI.

# Deploy

Set the deploy target to the box's tailnet address and push the server files:

```bash
export DEPLOY_HOST="mc-box.<your-tailnet>.ts.net"
export DEPLOY_USER="$(whoami)"
make deploy
```

`make deploy` runs `scripts/deploy.sh`. It copies `server/` to
`/opt/minecraft/paper` on the box, installs the systemd units to
`/etc/systemd/system`, reloads systemd, and restarts `paper.service`.

## How you know the deploy finished

The last block of output is:

```text
--- service state ---
   Active: active (running)
```

If you see `Active: active (running)`, the deploy succeeded and the server is
up. If the state is `failed`, read the logs before trying again.

# Public identity

The box exposes its public IP through the OpenTofu output `public_ip`. Read it
with `tofu output`:

```bash
tofu -chdir=infra output -raw public_ip
```

Use that IP only for the initial SSH session to install Tailscale. After the
box joins the tailnet, its real identity for players and operators is the
tailnet address:

```text
mc-box.<your-tailnet>.ts.net
```

Players connect with:

```text
mc-box.<your-tailnet>.ts.net:25575
```

The port `25575` matches `server-port` in `server/server.properties`.

# Overnight Chunky pregeneration

Before the first player joins, pregenerate the world so the first session is
not spent loading chunks. The box has the Chunky plugin installed.

1. Open the server console or SSH to the box and run:

```bash
make ssh
sudo -u minecraft screen -S mc -r
```

Or attach to the running Paper console through any method that gives you the
server prompt.

2. Set the world and radius, then start:

```bash
chunky world hearth
chunky radius 1000
chunky start
```

The radius is `1000` blocks. Pregenerating a 1000-block radius around spawn
overnight keeps the first play session free of chunk-generation lag.

3. Let it run overnight. Depending on CPU luck and capacity, this can take
   several hours.

4. Confirm completion with:

```bash
chunky cancel
```

If Chunky reports no active tasks, pregeneration is done.

# Whitelist

The server accepts exactly four players. Add them one at a time from the
server console or by SSHing to the box and running:

```bash
make ssh
sudo -u minecraft tmux attach -t mc
```

At the Paper console, run for each friend:

```text
whitelist add Alice
whitelist add Bob
whitelist add Carol
whitelist add Dan
```

Then enable the whitelist:

```text
whitelist on
```

Confirm the list:

```text
whitelist list
```

You should see exactly four names. If `whitelist list` shows more or fewer,
remove or add names until it shows four.

# Day-two operations

## Check status

```bash
make ssh
systemctl status paper.service
```

## Follow logs

```bash
make ssh
sudo journalctl -u paper.service -f
```

## Restart the server

```bash
make ssh
sudo systemctl restart paper.service
```

## Push a config change

1. Edit the file you want to change under `server/` (for example
   `server/server.properties`).
2. Run:

```bash
make deploy
```

The deploy copies the changed files, reloads systemd, and restarts the service.

# Accepted risks

This plan is designed to stay inside OCI Always Free limits. That means three
risks are accepted, not solved.

## No automated backups

There are no automated backups. Before you bump the Paper version or change a
plugin pin, manually copy the world:

```bash
cp -r world world.bak
```

That is the only backup mechanism. If the world is corrupted and you did not
make a manual copy, it is gone.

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

The plan above is intended to cost $0 forever while OCI Always Free capacity
is available. If that stops being true, the documented exit is a paid Vultr VM
in São Paulo.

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

- **Prerequisites:** you create a Vultr API key instead of an OCI API key, and
  you point Terraform at the Vultr provider instead of OCI.
- **First apply:** there is no capacity-retry loop; Vultr usually has stock.
  You run `tofu apply` directly or use Vultr's console.
- **Public identity:** Vultr assigns a public IP; Tailscale remains the
  perimeter, so the connect address stays a tailnet name.
- **In-place resize:** if you need more RAM or CPU later, open the Vultr
  console, choose the instance, click **Resize**, pick a larger plan, and
  reboot. The world files stay in place.
- **Accepted risks:** the same risks apply; Vultr does not add automated
  backups unless you buy them, so `cp -r world world.bak` remains the only
  backup.

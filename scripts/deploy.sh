#!/usr/bin/env bash
# Push server/ to the box over the tailnet and restart the service.
# `scripts/deploy.sh ssh` opens a shell and `scripts/deploy.sh console` attaches
# to the Paper console; neither deploys anything.
# Needs a reachable host and passwordless sudo for rsync + systemctl.
set -euo pipefail

DEPLOY_HOST="${DEPLOY_HOST:-}"
: "${DEPLOY_USER:=ubuntu}"
: "${SERVICE:=paper.service}"
: "${DRY_RUN:=0}"
UNIT_DIR="/etc/systemd/system"

# The unit is the single source of truth for the box path: deploying anywhere
# else would restart a service that still reads the old directory.
UNIT_FILE="server/${SERVICE}"
REMOTE_DIR="$(sed -n 's/^WorkingDirectory=//p' "${UNIT_FILE}")"

if [ -z "$DEPLOY_HOST" ]; then
    echo "DEPLOY_HOST is not set" >&2
    exit 1
fi
if [ -z "$REMOTE_DIR" ]; then
    echo "${UNIT_FILE} does not set WorkingDirectory" >&2
    exit 1
fi

SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=5)
TARGET="${DEPLOY_USER}@${DEPLOY_HOST}"

# Shell access, kept apart from the deploy path.
if [ "${1:-}" = "ssh" ]; then
    exec ssh -t "${TARGET}"
fi

# The unit runs Paper inside screen session "mc"; attach to it to type commands
# such as `chunky start` or `whitelist add`. The session is detached, so -r;
# add -x if a second window is already attached.
if [ "${1:-}" = "console" ]; then
    exec ssh -t "${TARGET}" sudo -u minecraft screen -r mc
fi

# rsync runs as root on the box: the working directory belongs to the locked
# minecraft user, so the files are handed back to minecraft and the units stay
# root-owned. -n fails fast instead of hanging on a password prompt.
RSYNC_BASE=(-avz --checksum --rsync-path="sudo -n rsync")
CONFIG_RSYNC=(rsync "${RSYNC_BASE[@]}" --chown=minecraft:minecraft
              --exclude '*.service' --exclude 'cloud-init.yaml'
              "server/" "${TARGET}:${REMOTE_DIR}/")
UNIT_RSYNC=(rsync "${RSYNC_BASE[@]}" --chown=root:root --chmod=0644
            --include '*.service' --include '*.timer' --exclude '*'
            "server/" "${TARGET}:${UNIT_DIR}/")
REACH=(ssh "${SSH_OPTS[@]}" "${TARGET}" echo OK)
SUDO=(ssh "${SSH_OPTS[@]}" "${TARGET}" sudo -n)
SUDO_CHECK=("${SUDO[@]}" true)
RELOAD=("${SUDO[@]}" systemctl daemon-reload)
INSTALL_PLUGINS=("${SUDO[@]}" -u minecraft python3 -)
# Idempotent: activates the nightly RAM-reclaim timer on first deploy.
TIMER_ON=("${SUDO[@]}" systemctl enable --now paper-restart.timer)
RESTART=("${SUDO[@]}" systemctl restart "${SERVICE}")
STATUS=("${SUDO[@]}" systemctl status "${SERVICE}" --no-pager)

if [ "$DRY_RUN" = "1" ]; then
    printf '%s\n' "${REACH[*]}" "${SUDO_CHECK[*]}" "${CONFIG_RSYNC[*]}" \
        "${UNIT_RSYNC[*]}" "${INSTALL_PLUGINS[*]} < scripts/install_plugins.py" \
        "${RELOAD[*]}" "${TIMER_ON[*]}" "${RESTART[*]}" "${STATUS[*]}"
    exit 0
fi

if ! "${REACH[@]}" >/dev/null 2>&1; then
    echo "host ${DEPLOY_HOST} did not answer" >&2
    exit 1
fi
if ! "${SUDO_CHECK[@]}" >/dev/null 2>&1; then
    echo "host ${DEPLOY_HOST} does not offer passwordless sudo for ${DEPLOY_USER}" >&2
    exit 1
fi

echo "--- changed files ---"
"${CONFIG_RSYNC[@]}"
"${UNIT_RSYNC[@]}"
echo "--- install hash-pinned plugins ---"
"${INSTALL_PLUGINS[@]}" < scripts/install_plugins.py

# Report the outcome even when the new configuration stops the service: the
# state and the restart result are what the operator needs to fix it.
rc=0
"${RELOAD[@]}" || rc=$?
"${TIMER_ON[@]}" || rc=$?
"${RESTART[@]}" || rc=$?
echo "--- service state ---"
"${STATUS[@]}" || rc=$(( rc ? rc : 1 ))
exit "$rc"

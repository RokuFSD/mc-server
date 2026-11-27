#!/usr/bin/env bash
set -euo pipefail

DEPLOY_HOST="${DEPLOY_HOST:-}"
DEPLOY_USER="${DEPLOY_USER:-$(whoami)}"
REMOTE_DIR="${REMOTE_DIR:-/opt/minecraft/paper}"
SERVICE="${SERVICE:-$(basename server/paper.service)}"
DRY_RUN="${DRY_RUN:-0}"

if [ -z "$DEPLOY_HOST" ]; then
    echo "DEPLOY_HOST is not set" >&2
    exit 1
fi

if [ "$DRY_RUN" = "1" ]; then
    echo "ssh -o BatchMode=yes -o ConnectTimeout=5 ${DEPLOY_USER}@${DEPLOY_HOST} echo OK"
    echo "rsync -avz --checksum server/ ${DEPLOY_USER}@${DEPLOY_HOST}:${REMOTE_DIR}/"
    echo "ssh -o BatchMode=yes ${DEPLOY_USER}@${DEPLOY_HOST} sudo systemctl restart ${SERVICE}"
    echo "ssh -o BatchMode=yes ${DEPLOY_USER}@${DEPLOY_HOST} sudo systemctl status ${SERVICE}"
    exit 0
fi

if ! ssh -o BatchMode=yes -o ConnectTimeout=5 "${DEPLOY_USER}@${DEPLOY_HOST}" echo OK >/dev/null 2>&1; then
    echo "host ${DEPLOY_HOST} did not answer" >&2
    exit 1
fi

RSYNC_OUTPUT=$(rsync -avz --checksum "server/" "${DEPLOY_USER}@${DEPLOY_HOST}:${REMOTE_DIR}/" 2>&1)

ssh -o BatchMode=yes "${DEPLOY_USER}@${DEPLOY_HOST}" sudo systemctl restart "${SERVICE}"
echo "--- service state ---"
ssh -o BatchMode=yes "${DEPLOY_USER}@${DEPLOY_HOST}" sudo systemctl status "${SERVICE}"
echo "--- changed files ---"
echo "${RSYNC_OUTPUT}" | grep -v -E '^(sending incremental file list|sent |received |total size|bytes/sec|speedup)' || true

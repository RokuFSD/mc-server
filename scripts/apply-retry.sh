#!/usr/bin/env bash
# Capacity-retry wrapper for `tofu apply` in sa-saopaulo-1.
#
# Environment variables:
#   TOFU_BIN               tofu executable (default: tofu)
#   RETRY_SLEEP            seconds between attempts (default: 0)
#   APPLY_RETRY_DELAY_SECONDS  alias for RETRY_SLEEP
#   RETRY_ATTEMPTS_PRIMARY attempts at full size before falling back (default: 3)
#   RETRY_MAX_ATTEMPTS     hard cap on total attempts (default: 6)

set -euo pipefail

TOFU_BIN="${TOFU_BIN:-tofu}"
DELAY_SECONDS="${RETRY_SLEEP:-${APPLY_RETRY_DELAY_SECONDS:-0}}"
PRIMARY_ATTEMPTS="${RETRY_ATTEMPTS_PRIMARY:-3}"
MAX_ATTEMPTS="${RETRY_MAX_ATTEMPTS:-6}"

SHAPE="VM.Standard.A1.Flex"
PRIMARY_OCPU=2
PRIMARY_MEM=12
FALLBACK_OCPU=1
FALLBACK_MEM=6

current_ocpu="$PRIMARY_OCPU"
current_mem="$PRIMARY_MEM"

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    if [ "$attempt" -gt "$PRIMARY_ATTEMPTS" ]; then
        current_ocpu="$FALLBACK_OCPU"
        current_mem="$FALLBACK_MEM"
    fi

    echo "attempt $attempt/$MAX_ATTEMPTS: $SHAPE $current_ocpu OCPU / $current_mem GB"

    set +e
    output=$("$TOFU_BIN" -chdir=infra apply -auto-approve -input=false \
        -var "shape=$SHAPE" \
        -var "ocpus=$current_ocpu" \
        -var "memory_in_gbs=$current_mem" 2>&1)
    status=$?
    set -e

    if [ "$status" -eq 0 ]; then
        echo "success: $SHAPE $current_ocpu OCPU / $current_mem GB"
        exit 0
    fi

    echo "$output" >&2

    if ! grep -qi "Out of host capacity" <<< "$output"; then
        exit "$status"
    fi

    if [ "$attempt" -lt "$MAX_ATTEMPTS" ]; then
        sleep "$DELAY_SECONDS"
    fi
done

exit 1

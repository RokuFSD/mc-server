#!/usr/bin/env bash
# Capacity-retry wrapper for `tofu apply` in sa-saopaulo-1.
#
# Environment variables:
#   TOFU_BIN               tofu executable (default: tofu)
#   RETRY_SLEEP            seconds between attempts (default: 60)
#   APPLY_RETRY_DELAY_SECONDS  alias for RETRY_SLEEP
#   RETRY_BUDGET_SECONDS   total wall-clock budget for the whole loop (default: 3600)
#   RETRY_ATTEMPTS_PRIMARY attempts at full size before falling back (default: 3)
#   RETRY_MAX_ATTEMPTS     hard cap on total attempts (default: 6)
#   RETRY_AD_COUNT         availability domains to rotate through (default: 3)

set -euo pipefail

TOFU_BIN="${TOFU_BIN:-tofu}"
DELAY_SECONDS="${RETRY_SLEEP:-${APPLY_RETRY_DELAY_SECONDS:-60}}"
BUDGET_SECONDS="${RETRY_BUDGET_SECONDS:-3600}"
PRIMARY_ATTEMPTS="${RETRY_ATTEMPTS_PRIMARY:-3}"
MAX_ATTEMPTS="${RETRY_MAX_ATTEMPTS:-6}"
AD_COUNT="${RETRY_AD_COUNT:-3}"

need_int() {
    case "$2" in
        ''|*[!0-9]*) echo "$1 must be a non-negative integer, got '$2'" >&2; exit 2 ;;
    esac
}

need_int RETRY_SLEEP "$DELAY_SECONDS"
need_int RETRY_BUDGET_SECONDS "$BUDGET_SECONDS"
need_int RETRY_ATTEMPTS_PRIMARY "$PRIMARY_ATTEMPTS"
need_int RETRY_MAX_ATTEMPTS "$MAX_ATTEMPTS"
need_int RETRY_AD_COUNT "$AD_COUNT"

# A previous successful launch pins its availability domain in
# infra/terraform.tfvars. Honor the pin instead of rotating: a later apply
# that moved the AD would replace the instance wholesale.
AD_PIN="$(sed -n 's/^availability_domain_index *= *\([0-9][0-9]*\).*/\1/p' infra/terraform.tfvars 2>/dev/null || true)"

# The shape is a literal in infra/main.tf and is not a variable there, so only
# ocpus and memory_in_gbs are passed as overrides.
SHAPE="VM.Standard.A1.Flex"
PRIMARY_OCPU=2
PRIMARY_MEM=12
FALLBACK_OCPU=1
FALLBACK_MEM=6

current_ocpu="$PRIMARY_OCPU"
current_mem="$PRIMARY_MEM"
start=$SECONDS

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    elapsed=$((SECONDS - start))
    if [ "$elapsed" -ge "$BUDGET_SECONDS" ]; then
        echo "giving up: ${BUDGET_SECONDS}s retry budget exhausted after $((attempt - 1)) attempts" >&2
        exit 1
    fi

    if [ "$attempt" -gt "$PRIMARY_ATTEMPTS" ]; then
        current_ocpu="$FALLBACK_OCPU"
        current_mem="$FALLBACK_MEM"
    fi

    if [ -n "$AD_PIN" ]; then
        ad_index="$AD_PIN"
    else
        ad_index=$(( (attempt - 1) % AD_COUNT ))
    fi

    echo "attempt $attempt/$MAX_ATTEMPTS: $SHAPE $current_ocpu OCPU / $current_mem GB in availability domain index $ad_index"

    set +e
    output=$("$TOFU_BIN" -chdir=infra apply -auto-approve -input=false \
        -var "ocpus=$current_ocpu" \
        -var "memory_in_gbs=$current_mem" \
        -var "availability_domain_index=$ad_index" 2>&1)
    status=$?
    set -e

    if [ "$status" -eq 0 ]; then
        echo "success: $SHAPE $current_ocpu OCPU / $current_mem GB in availability domain index $ad_index"
        if [ -z "$AD_PIN" ]; then
            cat > infra/terraform.tfvars <<EOF
# Written by scripts/apply-retry.sh: the launch above succeeded in this
# availability domain, so later applies stay there instead of replacing
# the instance. Git-ignored; delete only if you intend to move the box.
availability_domain_index = $ad_index
EOF
        fi
        exit 0
    fi

    echo "$output" >&2

    if ! grep -qi "Out of host capacity" <<< "$output"; then
        exit "$status"
    fi

    if [ "$attempt" -lt "$MAX_ATTEMPTS" ]; then
        left=$((BUDGET_SECONDS - elapsed))
        if [ "$DELAY_SECONDS" -lt "$left" ]; then left="$DELAY_SECONDS"; fi
        if [ "$left" -gt 0 ]; then sleep "$left"; fi
    fi
done

exit 1

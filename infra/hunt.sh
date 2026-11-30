#!/usr/bin/env bash
# Capacity hunter: runs on the free x86 micro (mc-box-hunter) and launches
# the real ARM box whenever Oracle frees an A1 slot, then exits.
# Credentials come from the instance itself (instance principal), so no
# permanent key exists anywhere.
set -euo pipefail

. /etc/mc-hunt/spec.env
OCI=(oci --auth instance_principal)
SLEEP="${HUNT_SLEEP:-60}"
SHAPE="VM.Standard.A1.Flex"
IFS=',' read -r -a ADS <<< "$AD_NAMES"

# Never launch a second box: the operator may have imported one, or an
# earlier hunt already won.
existing=$("${OCI[@]}" compute instance list --compartment-id "$COMPARTMENT_ID" \
    --display-name "$INSTANCE_NAME" --all 2>/dev/null | grep -c '"id"' || true)
if [ "${existing:-0}" -gt 0 ]; then
    echo "${INSTANCE_NAME} already exists; nothing to hunt"
    exit 0
fi

attempt=0
while :; do
    attempt=$((attempt + 1))
    ad="${ADS[$(( (attempt - 1) % ${#ADS[@]} ))]}"
    if [ "$attempt" -gt $(( 3 * ${#ADS[@]} )) ]; then
        ocpus=1
        mem=6
    else
        ocpus=2
        mem=12
    fi
    metadata=$(printf '{"user_data": "%s", "tailscale_authkey": "%s", "tailscale_hostname": "%s"}' \
        "$USER_DATA_B64" "$TAILSCALE_AUTHKEY" "$INSTANCE_NAME")

    echo "attempt $attempt: $SHAPE $ocpus OCPU / $mem GB in $ad"
    if "${OCI[@]}" compute instance launch \
        --compartment-id "$COMPARTMENT_ID" \
        --availability-domain "$ad" \
        --display-name "$INSTANCE_NAME" \
        --shape "$SHAPE" \
        --shape-config "{\"ocpus\": ${ocpus}, \"memoryInGBs\": ${mem}}" \
        --subnet-id "$SUBNET_ID" \
        --image-id "$IMAGE_ID" \
        --metadata "$metadata" >/var/log/mc-hunt-launch.log 2>&1; then
        echo "captured: ${INSTANCE_NAME} launched in ${ad} (${ocpus} OCPU / ${mem} GB)"
        exit 0
    fi
    # Capacity errors are the expected case; transient policy/auth errors also
    # just wait. The hunter is disposable and the operator re-arms it with
    # `make apply`.
    sleep "$SLEEP"
done

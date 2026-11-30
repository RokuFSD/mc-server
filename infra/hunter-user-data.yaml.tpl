#cloud-config
# First-boot setup for the capacity hunter micro (mc-box-hunter).
# It installs the OCI CLI, writes the launch spec and the hunt script, and
# starts a oneshot service that keeps trying until the ARM box exists.

packages:
  - python3-pip

write_files:
  - path: /etc/mc-hunt/spec.env
    permissions: '0600'
    encoding: base64
    content: ${spec_b64}
  - path: /usr/local/bin/mc-hunt
    permissions: '0755'
    encoding: base64
    content: ${hunt_b64}
  - path: /etc/systemd/system/mc-hunt.service
    permissions: '0644'
    content: |
      [Unit]
      Description=Launch the mc-box instance when Oracle frees an ARM slot
      After=network-online.target
      Wants=network-online.target

      [Service]
      Type=oneshot
      RemainAfterExit=yes
      # A capture or an already-existing box exits 0 and the hunter stays
      # down; only real failures restart it.
      ExecStart=/usr/local/bin/mc-hunt
      Restart=on-failure
      RestartSec=120

      [Install]
      WantedBy=multi-user.target

runcmd:
  - sh -c 'pip3 install --break-system-packages oci-cli || pip3 install oci-cli'
  - systemctl daemon-reload
  - systemctl enable --now mc-hunt.service

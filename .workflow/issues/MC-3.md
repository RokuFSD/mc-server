---
id: MC-3
title: Network: default VCN, closed security list, reserved public IP
kind: enhancement
source: .workflow/sources/README.md
depends_on: [MC-2]
status: todo
risk: medium
---

## What to build

Reachable but not exposed. The module declares the tenancy's default VCN and subnet as data sources rather than building new ones, a security list that admits no ingress from `0.0.0.0/0` on any port — no public SSH, no public game port; access is over the tailnet — with egress unrestricted so plugin downloads and apt work, and a reserved public IP that survives stop/start and resize and is attached to the instance's primary private IP.

Nothing in this layer requires a hardcoded subnet or VCN OCID: the tenancy's defaults are looked up at plan time so the module works on any Always Free account.

## Acceptance criteria

- [ ] The assertion suite proves the network shape: the default VCN and subnet are discovered rather than hardcoded, the security list admits no ingress from 0.0.0.0/0 on any port (SSH and gameplay arrive over the tailnet), egress is unrestricted, and a reserved public IP resource exists and is attached to the instance's primary private IP
      check: python3 scripts/tests/check.py network
- [ ] The module still validates after the network layer is added
      check: tofu -chdir=infra validate

## Notes

The tailnet is the perimeter: no public 22 and no public 25565, no DDoS surface, no whitelist babysitting. Use the tenancy's default VCN/subnet through data sources instead of creating a VCN — less code and it matches what the console shows the operator.

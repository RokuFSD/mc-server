---
id: MC-4
title: Instance: A1 Flex box, boot volume, cloud-init wiring
kind: enhancement
source: .workflow/sources/README.md
depends_on: [MC-3]
status: todo
risk: medium
---

## What to build

The free-tier box is created from the repo. One `VM.Standard.A1.Flex` instance runs in the default subnet with 2 OCPU, 12 GB memory and a 100 GB boot volume on an arm64 Ubuntu LTS image, using the fully qualified shape so the region cannot silently substitute a different one, and attached to the reserved public IP created by the network layer.

Two limits are enforced by code and by a test rather than by prose: OCPU count and memory can never exceed the Always Free ceiling (2 / 12) — the module's defaults sit exactly at it and the assertion suite fails if a future edit raises them — and the shape stays ARM, since switching to x86 leaves the free tier.

First-boot configuration is handed to cloud-init from a file that lives in the repository's server directory, so the same file the operator can read is the one the box boots with.

## Acceptance criteria

- [ ] The assertion suite proves the box: shape VM.Standard.A1.Flex, 2 OCPU, 12 GB memory, 100 GB boot volume, arm64-compatible platform image (Ubuntu LTS arm64), attached to the reserved public IP in the default subnet, and cloud-init first-boot data passed as a file from the server/ directory — plus a hard guard test that fails if any default for OCPU or memory exceeds the Free-tier ceiling of 2 / 12
      check: python3 scripts/tests/check.py instance
- [ ] The module validates with the instance and reserved-IP attachment in place
      check: tofu -chdir=infra validate

## Notes

Hard limits from the source: never exceed 2 OCPU / 12 GB (above that Oracle bills roughly $7 per OCPU per month) and never change region. The shape is the ARM A1 Flex free tier. The cloud-init file itself is built in a later slice; this one wires the reference so the box boots with whatever that slice provides.

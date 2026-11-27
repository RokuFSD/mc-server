---
id: MC-2
title: Infra root module: OCI provider, region, Free-tier variables
kind: enhancement
source: .workflow/sources/README.md
depends_on: [MC-1]
status: done
risk: low
---

## What to build

The repository can describe the box. An OpenTofu root module in `infra/` pins the official OCI provider to the 9.x series and requires OpenTofu 1.13 or newer, defaults the region to `sa-saopaulo-1` with `sa-vinhedo-1` documented as the fallback (the tenancy's home region is permanent, so this is a variable, never a hardcoded literal), and gives every object a name/display-name derived from one instance-name variable so the box is identifiable in the OCI console.

The Free-tier limits that cost money if exceeded live in variables with safe defaults — OCPU count, memory in GB, boot volume size — so a plan that would bill the operator is a visible variable change, not a buried literal. Provider authentication comes from the operator's `~/.oci/config`; no private key, API fingerprint, auth key or tfvars with secrets is committed, and a `.tfvars.example` documents the input without values.

`tofu init` and `tofu validate` succeed with no credentials, and `make plan` is wired to this module.

## Acceptance criteria

- [ ] The infrastructure module is canonical OpenTofu formatting: `fmt -check -recursive` reports no diff
      check: tofu -chdir=infra fmt -check -recursive
- [ ] The module initializes and validates cleanly against the officially released OCI provider, with no credentials present in the repo
      check: tofu -chdir=infra validate
- [ ] The assertion suite proves the module's declared facts: OCI provider pinned to the 9.x series, OpenTofu 1.13 or newer required, region defaulting to sa-saopaulo-1 with sa-vinhedo-1 documented as the fallback, ARM A1 shape and Free-tier size expressed as variables with printable defaults, and no private key, API fingerprint or auth key anywhere in the tree
      check: python3 scripts/tests/check.py infra

## Notes

The region is permanent for an OCI tenancy (the account's home region), so it must be a documented variable with a safe default rather than a hardcoded literal. Secrets live outside the repo (~/.oci/config for the provider, the Tailscale auth key in the environment as TF_VAR_...), and the executor has no OCI credentials, so nothing here may need a real API call.

---
id: MC-1
title: Toolchain skeleton: make check and operator targets
kind: enhancement
source: .workflow/sources/README.md
depends_on: []
status: todo
risk: low
---

## What to build

One command proves the repository is sound: `make check` runs, as separate named steps, (a) a shell syntax check of every script under `scripts/`, (b) the repository assertion suite, (c) OpenTofu formatting and validation when an `infra/` module exists, and stops at the first failing step with its output. On the tree at the end of this slice `make check` passes.

The same Makefile exposes the operator targets the project promises — `plan`, `apply`, `deploy`, `ssh`, `destroy` — each a thin one-liner over OpenTofu or the deployment script, and `make help` lists them with one line of purpose each. Targets that cannot work yet (no `infra/`, no deploy script) say so in one readable line and exit nonzero instead of doing something surprising.

The assertion suite is a plain python3 script (PyYAML is already installed) with one named group per area, each group failing with a message naming the file and the expectation. `make check` runs all groups.

## Acceptance criteria

- [ ] `make check` reports its steps by name (shell syntax, assertions, Tofu when present), runs them in that order, and a deliberately broken script under `scripts/` makes it fail at the shell-syntax step with that script named
      check: python3 scripts/tests/check.py skeleton-steps
- [ ] `make help` lists plan, apply, deploy, ssh, destroy and check with one line of purpose each, and a target that cannot work yet exits nonzero with a readable message instead of doing something surprising
      check: python3 scripts/tests/check.py skeleton-targets

## Notes

Greenfield: this slice is the tracer bullet every later slice grounds its checks on. The gates (`make check`) and the allowlist are already configured in .workflow/config.json. OpenTofu is installed by the workflow setup to ~/.local/bin (present on PATH); do not add an install step to the repo.

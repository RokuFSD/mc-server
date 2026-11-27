---
id: MC-9
title: Capacity retry: loop apply on out-of-capacity, 1 OCPU fallback
kind: enhancement
source: .workflow/sources/README.md
depends_on: [MC-4]
status: blocked
risk: medium
---

## What to build

`make apply` succeeds even when São Paulo has no capacity. A wrapper script loops `tofu apply`, recognises the out-of-host-capacity failure, waits between attempts with a bounded total budget, and after a configured number of attempts falls back to the smallest still-sufficient shape (1 OCPU / 6 GB) and keeps trying, printing each attempt with the shape it is requesting and finally which shape succeeded.

Any error that is not out of capacity — authentication, a rejected shape, a quota or permission error — stops the loop immediately and surfaces tofu's own message with a nonzero exit, because retrying it would hide the real problem. The script never requests more than the Free-tier ceiling.

## Acceptance criteria

- [ ] The retry script is syntactically valid shell
      check: bash -n scripts/apply-retry.sh
- [ ] Driven by a fake tofu executable: two out-of-capacity errors before success produce exactly the expected number of retries and no downgrade, a permanent capacity error produces the 1 OCPU / 6 GB fallback attempt and reports which shape won, and a non-capacity error (for example a failed authentication) stops the loop at once with tofu's message and a nonzero exit
      check: python3 scripts/tests/check.py retry
- [ ] The script never raises OCPU or memory above 2 / 12 and never attempts a fallback to an x86 shape; every attempt it prints names the shape, OCPU and memory it is about to request
      check: python3 scripts/tests/check.py retry-limits

## Notes

'Out of host capacity' in São Paulo is the expected first-run experience, not an error: the loop is the documented answer. The 1 OCPU / 6 GB fallback is still about 50% more than four players need, so it is a real path, not a degraded one. Anything that is not a capacity error must surface immediately — a retry loop that swallows authentication failures hides the actual problem for hours.

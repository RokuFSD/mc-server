#!/usr/bin/env python3
"""Repository assertion suite.

Usage:
    python3 scripts/tests/check.py [group_name ...]

If no group names are given, all registered groups are run.
"""

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

FAILURES = []
GROUPS = {}

REQUIRED_TARGETS = ["plan", "apply", "deploy", "ssh", "destroy", "check"]


def expect(file, condition, message):
    """Record a failure unless *condition* is true.

    *file* names the file under test; *message* describes the expectation.
    """
    if not condition:
        FAILURES.append(f"{file}: {message}")


def group(name):
    """Decorator that registers a named assertion group."""
    def decorator(func):
        GROUPS[name] = func
        return func
    return decorator


def makefile_text():
    """Return the contents of the Makefile, or None if it does not exist."""
    path = Path("Makefile")
    if not path.exists():
        return None
    return path.read_text()


def target_body(text, target):
    """Return the recipe body of *target* as a single string."""
    if text is None:
        return ""
    lines = text.splitlines()
    in_target = False
    body_lines = []
    target_re = re.compile(rf"^{re.escape(target)}\s*:")
    for line in lines:
        if in_target:
            # A new rule (target or directive like .PHONY) ends the recipe.
            if line and not line.startswith("\t") and ":" in line:
                break
            if line.startswith("\t"):
                body_lines.append(line.lstrip("\t"))
            # Blank or comment lines inside a recipe are ignored.
        else:
            stripped = line.split("#", 1)[0].rstrip()
            if target_re.match(stripped):
                in_target = True
    return "\n".join(body_lines)


def step_index(body, pattern):
    """Return the line index of the first recipe line matching *pattern*."""
    for i, line in enumerate(body.splitlines()):
        if re.search(pattern, line):
            return i
    return None


@group("skeleton-steps")
def check_skeleton_steps():
    """Verify that `make check` exists and runs the right steps in order."""
    mf = makefile_text()
    expect("Makefile", mf is not None, "Makefile must exist")
    if mf is None:
        return

    expect("Makefile", ".PHONY" in mf, "Makefile must declare .PHONY")
    check_body = target_body(mf, "check")
    expect("Makefile", check_body, "Makefile must define a check target")
    if not check_body:
        return

    shell_idx = step_index(check_body, r"bash\s+-n")
    check_py_idx = step_index(check_body, r"python3\s+scripts/tests/check\.py")
    tofu_idx = step_index(check_body, r"tofu\s+-chdir=infra")

    expect("Makefile", shell_idx is not None,
           "check target must run a shell syntax check (bash -n)")
    expect("Makefile", check_py_idx is not None,
           "check target must run python3 scripts/tests/check.py")
    expect("Makefile", shell_idx is not None and check_py_idx is not None
           and shell_idx < check_py_idx,
           "shell syntax check must run before the assertion suite")
    expect("Makefile", tofu_idx is not None,
           "check target must run OpenTofu checks when infra/ exists")
    expect("Makefile", tofu_idx is not None and check_py_idx is not None
           and check_py_idx < tofu_idx,
           "OpenTofu checks must run after the assertion suite")
    expect("Makefile", "infra/" in check_body or "-d infra" in check_body,
           "check target must conditionally skip OpenTofu checks when infra/ is absent")

    # Dynamic check: a deliberately broken script must fail `make check` at the
    # shell-syntax step and name the offending file. It runs against a throwaway
    # copy of the repository so a killed run cannot leave a broken fixture in the
    # live scripts/ tree the gate scans.
    with tempfile.TemporaryDirectory() as tmp:
        copy_root = Path(tmp)
        shutil.copy("Makefile", copy_root / "Makefile")
        shutil.copytree("scripts", copy_root / "scripts")
        broken = copy_root / "scripts" / "broken-syntax-test.sh"
        broken.write_text("#!/usr/bin/env bash\nif\nfi\n")

        result = subprocess.run(
            ["make", "check"],
            cwd=copy_root,
            capture_output=True,
            text=True,
            timeout=120,
        )
        output = result.stdout + result.stderr
        expect("Makefile", result.returncode != 0,
               "make check must exit nonzero when a script has shell syntax errors")
        expect("Makefile", "broken-syntax-test.sh" in output,
               f"shell-syntax step must name the broken script; output was: {output[:300]!r}")


@group("skeleton-targets")
def check_skeleton_targets():
    """Verify that the operator targets exist, are documented, and guard safely."""
    mf = makefile_text()
    expect("Makefile", mf is not None, "Makefile must exist")
    if mf is None:
        return

    expect("Makefile", target_body(mf, "help"), "Makefile must define a help target")

    # Each required operator target must exist.
    for target in REQUIRED_TARGETS:
        body = target_body(mf, target)
        expect("Makefile", body, f"Makefile must define target '{target}'")
        if not body:
            continue
        if target in ("plan", "apply", "destroy"):
            expect(f"Makefile [{target}]", "infra/" in body or "tofu -chdir=infra" in body,
                   f"{target} must reference infra/ or OpenTofu")
            expect(f"Makefile [{target}]", "-d infra" in body or "exit 1" in body,
                   f"{target} must guard against a missing infra/ directory")
        if target in ("deploy", "ssh"):
            expect(f"Makefile [{target}]", "scripts/deploy.sh" in body,
                   f"{target} must reference scripts/deploy.sh")
            expect(f"Makefile [{target}]", "-x scripts/deploy.sh" in body or "exit 1" in body,
                   f"{target} must guard against a missing scripts/deploy.sh")

    # `make help` must mention every promised target.
    help_result = subprocess.run(
        ["make", "help"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    help_output = help_result.stdout + help_result.stderr
    expect("Makefile [help]", help_result.returncode == 0,
           "make help must exit successfully")
    for target in REQUIRED_TARGETS:
        expect(f"Makefile [help]", re.search(rf"\b{re.escape(target)}\b", help_output) is not None,
               f"make help must list target '{target}'")

    # Targets that cannot work yet must exit nonzero with a readable message.
    if not Path("infra").exists():
        for target in ("plan", "apply", "destroy"):
            result = subprocess.run(
                ["make", target],
                capture_output=True,
                text=True,
                timeout=60,
            )
            output = result.stdout + result.stderr
            expect(f"Makefile [{target}]", result.returncode != 0,
                   f"make {target} must exit nonzero when infra/ is missing")
            expect(f"Makefile [{target}]", output.strip() != "",
                   f"make {target} must print a readable message when infra/ is missing")

    if not Path("scripts/deploy.sh").exists():
        for target in ("deploy", "ssh"):
            result = subprocess.run(
                ["make", target],
                capture_output=True,
                text=True,
                timeout=60,
            )
            output = result.stdout + result.stderr
            expect(f"Makefile [{target}]", result.returncode != 0,
                   f"make {target} must exit nonzero when scripts/deploy.sh is missing")
            expect(f"Makefile [{target}]", output.strip() != "",
                   f"make {target} must print a readable message when scripts/deploy.sh is missing")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Repository assertion suite with named groups.")
    parser.add_argument(
        "groups",
        nargs="*",
        metavar="GROUP",
        help="assertion groups to run (default: all)")
    args = parser.parse_args(argv)

    requested = args.groups
    if requested:
        unknown = [g for g in requested if g not in GROUPS]
        if unknown:
            print(f"Unknown group(s): {', '.join(unknown)}", file=sys.stderr)
            return 1
        order = requested
    else:
        order = list(GROUPS.keys())

    for name in order:
        GROUPS[name]()

    if FAILURES:
        print(f"FAILED: {len(FAILURES)} expectation(s) not met:")
        for failure in FAILURES:
            print(f"  - {failure}")
        return 1

    print(f"OK: all {len(order)} group(s) passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Repository assertion suite.

Usage:
    python3 scripts/tests/check.py [group_name ...]

If no group names are given, all registered groups are run.
"""

import argparse
import hashlib
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError:
    sys.exit(
        "check.py needs PyYAML: "
        "python3 -m pip install -r scripts/tests/requirements.txt"
    )

FAILURES = []
GROUPS = {}

REQUIRED_TARGETS = ["plan", "apply", "deploy", "ssh", "destroy", "check", "login"]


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


def top_level_blocks(text):
    """Parse top-level HCL blocks, returning list of (type, labels, body)."""
    pattern = re.compile(
        r'^\s*(\w+)(?:\s+"([^"]+)")?(?:\s+"([^"]+)")?\s*\{',
        re.MULTILINE,
    )
    blocks = []
    for match in pattern.finditer(text):
        block_type = match.group(1)
        labels = [g for g in match.groups()[1:] if g is not None]
        start = match.end() - 1  # index of opening '{'
        depth = 0
        end = start
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        body = text[start + 1 : end]
        blocks.append((block_type, labels, body))
    return blocks


def extract_default(block_body):
    """Return the literal right-hand side of `default = ...` in an HCL block."""
    match = re.search(r'default\s*=\s*([^\n]+)', block_body)
    if not match:
        return None
    value = match.group(1).strip()
    return value.strip('"').strip("'")


@group("skeleton-steps")
def check_skeleton_steps():
    """Verify that `make check` exists and runs the right steps in order."""
    mf = makefile_text()
    expect("Makefile", mf is not None, "Makefile must exist")
    if mf is None:
        return

    expect("Makefile", ".PHONY" in mf, "Makefile must declare .PHONY")
    expect("Makefile", "-include .env" in mf,
           "Makefile must load the git-ignored .env operator input file")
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
        if target == "login":
            expect("Makefile [login]", "oci session authenticate" in body,
                   "login must run `oci session authenticate` for short-lived tokens")
            expect("Makefile [login]", "mc-session" in body,
                   "login must use the mc-session profile that config_file_profile defaults to")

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


@group("infra")
def check_infra():
    """Verify the OpenTofu root module in infra/."""
    infra_dir = Path("infra")
    if not infra_dir.is_dir():
        expect("infra/", False, "infra/ directory must exist")
        return

    versions_tf = infra_dir / "versions.tf"
    variables_tf = infra_dir / "variables.tf"
    main_tf = infra_dir / "main.tf"
    outputs_tf = infra_dir / "outputs.tf"
    tfvars_example = infra_dir / ".tfvars.example"

    for f in (versions_tf, variables_tf, main_tf, outputs_tf, tfvars_example):
        expect(str(f), f.exists(), f"{f} must exist")

    if versions_tf.exists():
        versions_text = versions_tf.read_text()
        expect(
            str(versions_tf),
            re.search(r'required_version\s*=\s*"[~>=]+\s*1\.13', versions_text) is not None,
            "required_version must be 1.13.0 or newer",
        )
        expect(
            str(versions_tf),
            'oracle/oci' in versions_text,
            "must declare the oracle/oci provider",
        )
        expect(
            str(versions_tf),
            re.search(r'version\s*=\s*"~>\s*9\.', versions_text) is not None,
            "oci provider version must be pinned to the 9.x series",
        )

    if variables_tf.exists():
        variables_text = variables_tf.read_text()
        blocks = top_level_blocks(variables_text)
        var_defaults = {
            labels[0]: extract_default(body)
            for btype, labels, body in blocks
            if btype == "variable" and labels
        }

        expect("variables.tf", "region" in var_defaults, "must declare region variable")
        if "region" in var_defaults:
            expect(
                "variables.tf [region]",
                var_defaults["region"] == "sa-saopaulo-1",
                'region default must be "sa-saopaulo-1"',
            )
            region_body = next(
                (body for btype, labels, body in blocks if btype == "variable" and labels == ["region"]),
                "",
            )
            expect(
                "variables.tf [region]",
                "sa-vinhedo-1" in region_body or "sa-vinhedo-1" in variables_text,
                "region description must name sa-vinhedo-1 as the fallback",
            )

        expect(
            "variables.tf",
            "shape" not in var_defaults,
            "shape must not be an input: a TF_VAR_shape override would leave the Always Free ARM shape",
        )

        expected_defaults = {
            "instance_name": "mc-box",
            "availability_domain_index": "0",
            "config_file_profile": "mc-session",
            "compartment_ocid": "",
            "ocpus": "2",
            "memory_in_gbs": "12",
            "boot_volume_size_in_gbs": "100",
        }
        for var_name, expected_default in expected_defaults.items():
            expect(
                "variables.tf",
                var_defaults.get(var_name) == expected_default,
                f'{var_name} default must be "{expected_default}"',
            )

        expect(
            "variables.tf",
            "image_ocid" in var_defaults,
            "must declare image_ocid variable for the boot image",
        )

    if main_tf.exists():
        main_text = main_tf.read_text()
        blocks = top_level_blocks(main_text)
        provider_blocks = [
            body
            for btype, labels, body in blocks
            if btype == "provider" and labels and labels[0] == "oci"
        ]
        expect("main.tf", len(provider_blocks) >= 1, "must declare an oci provider block")
        if provider_blocks:
            provider_body = provider_blocks[0]
            expect(
                "main.tf [provider]",
                "config_file_profile" in provider_body,
                "provider must read config_file_profile from a variable",
            )
            expect(
                "main.tf [provider]",
                re.search(r'auth\s*=\s*"SecurityToken"', provider_body) is not None,
                'provider must set auth = "SecurityToken": operators log in with a\n'
                "short-lived browser session, never a permanent API key",
            )
            expect(
                "main.tf [provider]",
                re.search(r'region\s*=\s*var\.region', provider_body) is not None,
                "provider region must be var.region",
            )
            expect(
                "main.tf [provider]",
                "private_key" not in provider_body,
                "provider must not contain a private_key literal",
            )
            expect(
                "main.tf [provider]",
                "fingerprint" not in provider_body,
                "provider must not contain an API fingerprint literal",
            )
            expect(
                "main.tf [provider]",
                "auth_key" not in provider_body,
                "provider must not contain an auth_key literal",
            )

        resource_blocks = [
            body
            for btype, labels, body in blocks
            if btype == "resource" and labels and labels[0] == "oci_core_instance"
        ]
        expect("main.tf", len(resource_blocks) >= 1, "must declare an oci_core_instance resource")
        if resource_blocks:
            resource_body = resource_blocks[0]
            expect(
                "main.tf [instance]",
                re.search(r'shape\s*=\s*"VM\.Standard\.A1\.Flex"', resource_body) is not None,
                'instance shape must be the literal "VM.Standard.A1.Flex"',
            )
            expect(
                "main.tf [instance]",
                "ocpus" in resource_body and "var.ocpus" in resource_body,
                "instance ocpus must come from var.ocpus",
            )
            expect(
                "main.tf [instance]",
                "memory_in_gbs" in resource_body and "var.memory_in_gbs" in resource_body,
                "instance memory must come from var.memory_in_gbs",
            )
            expect(
                "main.tf [instance]",
                "boot_volume_size_in_gbs" in resource_body and "var.boot_volume_size_in_gbs" in resource_body,
                "instance boot volume size must come from var.boot_volume_size_in_gbs",
            )
            expect(
                "main.tf [instance]",
                "display_name" in resource_body and "var.instance_name" in resource_body,
                "instance display_name must come from var.instance_name",
            )

    if outputs_tf.exists():
        outputs_text = outputs_tf.read_text()
        blocks = top_level_blocks(outputs_text)
        output_names = [
            labels[0]
            for btype, labels, body in blocks
            if btype == "output" and labels
        ]
        expect("outputs.tf", "display_name" in output_names, "must output display_name")
        expect("outputs.tf", "id" in output_names, "must output id")

    # Forbidden-content scan: no private key, API fingerprint or auth key material.
    forbidden_terms = ["private_key", "fingerprint", "auth_key"]
    test_file = Path("scripts/tests/check.py").resolve()
    tracked_files = []
    try:
        git_result = subprocess.run(
            ["git", "ls-files"],
            capture_output=True, text=True, timeout=30,
        )
        if git_result.returncode == 0:
            tracked_files = [Path(p) for p in git_result.stdout.splitlines() if p]
    except FileNotFoundError:
        pass

    if not tracked_files:
        for p in Path(".").rglob("*"):
            if not p.is_file():
                continue
            if p.parts[0].startswith("."):
                continue
            if "scripts/tests" in str(p):
                continue
            tracked_files.append(p)

    for p in tracked_files:
        if p.resolve() == test_file or not p.exists():
            continue
        if any(part in (".workflow", "docs") for part in p.parts):
            # docs/ is prose: it has to name the OCI config fields the operator
            # copies by hand. Only code, config and units carry secret material.
            continue
        try:
            text = p.read_text(errors="ignore")
        except (IsADirectoryError, UnicodeDecodeError):
            continue
        for term in forbidden_terms:
            if term in text:
                expect(str(p), False, f"must not contain forbidden term '{term}'")


@group("network")
def check_network():
    """Verify the network layer is created from nothing and keeps a closed perimeter."""
    infra_dir = Path("infra")
    if not infra_dir.is_dir():
        expect("infra/", False, "infra/ directory must exist")
        return

    tf_files = list(infra_dir.rglob("*.tf"))
    expect("infra/", len(tf_files) > 0, "infra/ must contain .tf files")

    all_text = ""
    for tf_file in tf_files:
        try:
            text = tf_file.read_text()
        except (IsADirectoryError, UnicodeDecodeError):
            continue
        all_text += text + "\n"
        for pattern in (r"ocid1\.vcn", r"ocid1\.subnet"):
            expect(
                str(tf_file),
                re.search(pattern, text) is None,
                f"must not contain a literal VCN/subnet OCID matching {pattern!r}",
            )

    blocks = top_level_blocks(all_text)
    data_types = {labels[0] for btype, labels, body in blocks if btype == "data" and labels}
    resource_types = {labels[0] for btype, labels, body in blocks if btype == "resource" and labels}
    expect(
        "infra/main.tf",
        "oci_core_vcns" not in data_types,
        "must not discover a default VCN: OCI creates none, and VCNs carry no is_default flag",
    )
    expect(
        "infra/main.tf",
        "oci_core_vcn" in resource_types,
        "must create the VCN as a resource",
    )
    expect(
        "infra/main.tf",
        "oci_core_subnet" in resource_types,
        "must create the subnet as a resource",
    )
    expect(
        "infra/main.tf",
        "oci_core_internet_gateway" in resource_types,
        "must create an internet gateway so the box can egress",
    )
    route_table_blocks = [
        body
        for btype, labels, body in blocks
        if btype == "resource" and labels and labels[0] == "oci_core_default_route_table"
    ]
    expect(
        "infra/main.tf",
        len(route_table_blocks) > 0
        and re.search(r'destination\s*=\s*"0\.0\.0\.0/0"', route_table_blocks[0]) is not None
        and "oci_core_internet_gateway" in route_table_blocks[0],
        "the VCN's default route table must route 0.0.0.0/0 to the internet gateway",
    )
    expect(
        "infra/main.tf",
        re.search(r'assign_public_ip\s*=\s*false', all_text) is not None,
        "the instance VNIC must set assign_public_ip = false so the reserved IP is the only public address",
    )

    security_list_blocks = [
        (labels[0], body)
        for btype, labels, body in blocks
        if btype == "resource" and labels and "security_list" in labels[0]
    ]
    expect(
        "infra/main.tf",
        len(security_list_blocks) > 0,
        "must declare at least one security-list resource",
    )

    has_open_egress = False
    for res_type, body in security_list_blocks:
        # Parse nested ingress/egress rule blocks. A rule block is present if its
        # header appears; we inspect the text between consecutive rule headers or
        # the end of the parent block.
        for rule_header in re.finditer(
            r'(^|\n)\s*(ingress|egress)_security_rules\s*\{', body
        ):
            start = rule_header.end() - 1
            depth = 0
            end = start
            for i in range(start, len(body)):
                if body[i] == "{":
                    depth += 1
                elif body[i] == "}":
                    depth -= 1
                    if depth == 0:
                        end = i
                        break
            rule_body = body[start + 1 : end]
            direction = rule_header.group(2)
            if direction == "ingress":
                # The tailnet is the perimeter for ops; the public Minecraft
                # port is the one deliberate hole for no-Tailscale friends.
                # Whitelist + online-mode guard it, and only tcp/25575 may be
                # open: any other ingress rule (or a non-literal source) is the
                # bug an expression-valued source would hide from CIDR checks.
                proto = re.search(r'protocol\s*=\s*"([^"]+)"', rule_body)
                ports = re.search(r'min\s*=\s*(\d+)\s*\n\s*max\s*=\s*(\d+)', rule_body)
                src = re.search(r'source\s*=\s*"([^"]+)"', rule_body)
                ok = (
                    proto and proto.group(1) == "6"
                    and ports and ports.group(1) == "25575" and ports.group(2) == "25575"
                    and src and src.group(1) == "0.0.0.0/0"
                )
                expect(
                    "infra/main.tf",
                    ok,
                    f"{res_type} ingress must be exactly tcp/25575 from 0.0.0.0/0; found {rule_body.strip()[:80]!r}",
                )
            else:
                dest_match = re.search(r'destination\s*=\s*"([^"]+)"', rule_body)
                if dest_match and dest_match.group(1) == "0.0.0.0/0":
                    has_open_egress = True

    expect(
        "infra/main.tf",
        has_open_egress,
        "at least one security-list resource must allow egress to 0.0.0.0/0",
    )

    public_ip_blocks = [
        body
        for btype, labels, body in blocks
        if btype == "resource" and labels and labels[0] == "oci_core_public_ip"
    ]
    expect(
        "infra/main.tf",
        len(public_ip_blocks) > 0,
        "must declare an oci_core_public_ip resource",
    )
    if public_ip_blocks:
        expect(
            "infra/main.tf",
            re.search(r'lifetime\s*=\s*"RESERVED"', public_ip_blocks[0]) is not None,
            'oci_core_public_ip must have lifetime = "RESERVED"',
        )

    if public_ip_blocks:
        public_ip_body = public_ip_blocks[0]
        expect(
            "infra/main.tf",
            "private_ip_id" in public_ip_body,
            "oci_core_public_ip must set private_ip_id to attach to the instance",
        )
        expect(
            "infra/main.tf",
            re.search(r'private_ip_id\s*=\s*[^\n]*data\.oci_core_private_ips', public_ip_body) is not None,
            "private_ip_id must reference the primary private IP data source",
        )


@group("instance")
def check_instance():
    """Verify the A1 Flex instance sizing, image, boot volume, and network wiring."""
    infra_dir = Path("infra")
    if not infra_dir.is_dir():
        expect("infra/", False, "infra/ directory must exist")
        return

    variables_tf = infra_dir / "variables.tf"
    main_tf = infra_dir / "main.tf"

    if not variables_tf.exists():
        expect("variables.tf", False, "variables.tf must exist")
        return
    if not main_tf.exists():
        expect("main.tf", False, "main.tf must exist")
        return

    variables_text = variables_tf.read_text()
    main_text = main_tf.read_text()

    variables_blocks = top_level_blocks(variables_text)
    var_defaults = {
        labels[0]: extract_default(body)
        for btype, labels, body in variables_blocks
        if btype == "variable" and labels
    }

    # The shape is not an input: an override could leave the Always Free ARM shape.
    expect(
        "variables.tf [shape]",
        "shape" not in var_defaults,
        "shape must not be a variable",
    )
    expect(
        "main.tf [instance]",
        re.search(r'shape\s*=\s*"VM\.Standard\.A1\.Flex"', main_text) is not None,
        'instance shape must be the literal "VM.Standard.A1.Flex"',
    )

    # OCPU default and hard ceiling guard.
    ocpus_default = var_defaults.get("ocpus")
    expect(
        "variables.tf [ocpus]",
        ocpus_default is not None,
        "ocpus variable must have a default",
    )
    if ocpus_default is not None:
        try:
            ocpus_num = int(ocpus_default)
        except ValueError:
            ocpus_num = None
        expect(
            "variables.tf [ocpus]",
            ocpus_num is not None,
            "ocpus default must be an integer",
        )
        if ocpus_num is not None:
            expect(
                "variables.tf [ocpus]",
                ocpus_num <= 2,
                f"ocpus default ({ocpus_num}) must not exceed the Always Free ceiling of 2",
            )
            expect(
                "variables.tf [ocpus]",
                ocpus_num == 2,
                f"ocpus default ({ocpus_num}) must sit exactly at the Always Free ceiling of 2",
            )

    # Memory default and hard ceiling guard.
    memory_default = var_defaults.get("memory_in_gbs")
    expect(
        "variables.tf [memory_in_gbs]",
        memory_default is not None,
        "memory_in_gbs variable must have a default",
    )
    if memory_default is not None:
        try:
            memory_num = int(memory_default)
        except ValueError:
            memory_num = None
        expect(
            "variables.tf [memory_in_gbs]",
            memory_num is not None,
            "memory_in_gbs default must be an integer",
        )
        if memory_num is not None:
            expect(
                "variables.tf [memory_in_gbs]",
                memory_num <= 12,
                f"memory_in_gbs default ({memory_num}) must not exceed the Always Free ceiling of 12",
            )
            expect(
                "variables.tf [memory_in_gbs]",
                memory_num == 12,
                f"memory_in_gbs default ({memory_num}) must sit exactly at the Always Free ceiling of 12",
            )

    # Boot volume must be 100 GB.
    expect(
        "variables.tf [boot_volume_size_in_gbs]",
        var_defaults.get("boot_volume_size_in_gbs") == "100",
        "boot_volume_size_in_gbs default must be 100",
    )

    # The example must not name inputs the module removed: OpenTofu ignores an
    # undeclared value silently, so a stale name would keep the defaults.
    tfvars_example = infra_dir / ".tfvars.example"
    expect(".tfvars.example", tfvars_example.exists(), "must document the module inputs")
    if tfvars_example.exists():
        example_text = tfvars_example.read_text()
        for stale in ("instance_ocpus", "instance_memory_in_gbs", "shape =", "subnet_ocid"):
            expect(
                ".tfvars.example",
                stale not in example_text,
                f"must not set the removed input {stale!r}",
            )
        for current in ("ocpus", "memory_in_gbs"):
            expect(
                ".tfvars.example",
                re.search(rf"^#\s*{current}\s*=", example_text, re.M) is not None,
                f"must document the current input {current!r}",
            )

    # Image must be explicit and arm64 Ubuntu LTS.
    expect(
        "variables.tf [image_ocid]",
        "image_ocid" in var_defaults,
        "must declare image_ocid variable for the boot image",
    )
    if "image_ocid" in var_defaults:
        image_default = var_defaults["image_ocid"]
        has_image_ds = "oci_core_images" in main_text
        expect(
            "variables.tf [image_ocid]",
            bool(image_default) or has_image_ds,
            "image_ocid must have a default or the module must discover an Ubuntu arm64 LTS image via a data source",
        )
        if has_image_ds:
            expect(
                "main.tf [image]",
                "Canonical Ubuntu" in main_text,
                "the image data source must filter for Canonical Ubuntu",
            )
            expect(
                "main.tf [image]",
                re.search(r'shape\s*=\s*"VM\.Standard\.A1\.Flex"', main_text) is not None,
                "the image data source must request the arm64 A1 shape",
            )
            expect(
                "main.tf [image]",
                re.search(r'operating_system_version', main_text) is not None,
                "the image data source must filter on operating_system_version (LTS only)",
            )
            expect(
                "main.tf [image]",
                re.search(r'values\s*=\s*\["\^\(24\|26\)', main_text) is not None,
                'the LTS allowlist must be ["^(24|26)\\.04$"] so interim releases cannot match',
            )
            expect(
                "main.tf [image]",
                re.search(r'count\s*=\s*var\.image_ocid\s*==\s*""', main_text) is not None,
                "the image data source must only run when image_ocid is empty",
            )

    # Variable validation blocks must enforce the free-tier ceiling in code.
    ocpus_block = next(
        (body for btype, labels, body in variables_blocks
         if btype == "variable" and labels == ["ocpus"]),
        "",
    )
    expect(
        "variables.tf [ocpus]",
        "validation" in ocpus_block and "ocpus <= 2" in ocpus_block,
        "ocpus variable must have a validation block rejecting values above 2",
    )

    memory_block = next(
        (body for btype, labels, body in variables_blocks
         if btype == "variable" and labels == ["memory_in_gbs"]),
        "",
    )
    expect(
        "variables.tf [memory_in_gbs]",
        "validation" in memory_block and "memory_in_gbs <= 12" in memory_block,
        "memory_in_gbs variable must have a validation block rejecting values above 12",
    )

    # Inspect the instance resource.
    main_blocks = top_level_blocks(main_text)
    instance_blocks = [
        body
        for btype, labels, body in main_blocks
        if btype == "resource" and labels and labels[0] == "oci_core_instance"
    ]
    expect("main.tf", len(instance_blocks) >= 1, "must declare an oci_core_instance resource")
    if not instance_blocks:
        return

    instance_body = instance_blocks[0]

    expect(
        "main.tf [instance]",
        re.search(r'shape\s*=\s*"VM\.Standard\.A1\.Flex"', instance_body) is not None,
        'instance shape must be the literal "VM.Standard.A1.Flex"',
    )
    expect(
        "main.tf [instance]",
        re.search(r'ocpus\s*=\s*var\.ocpus', instance_body) is not None,
        "instance ocpus must come from var.ocpus",
    )
    expect(
        "main.tf [instance]",
        re.search(r'memory_in_gbs\s*=\s*var\.memory_in_gbs', instance_body) is not None,
        "instance memory must come from var.memory_in_gbs",
    )
    expect(
        "main.tf [instance]",
        re.search(r'boot_volume_size_in_gbs\s*=\s*var\.boot_volume_size_in_gbs', instance_body) is not None,
        "instance boot volume size must come from var.boot_volume_size_in_gbs",
    )
    expect(
        "main.tf [instance]",
        re.search(r'source_id\s*=\s*[^\n]*(var\.image_ocid|local\.image_ocid|data\.oci_core_images)', instance_body) is not None,
        "instance source_id must select the arm64 Ubuntu LTS image",
    )

    # Cloud-init first-boot data must come from a file under server/.
    expect(
        "main.tf [instance]",
        "user_data" in instance_body,
        "instance must pass cloud-init user_data",
    )
    expect(
        "main.tf [instance]",
        '../server/cloud-init.yaml' in instance_body,
        "instance user_data must read server/cloud-init.yaml from the repository",
    )
    expect(
        "main.tf [instance]",
        re.search(r'user_data\s*=\s*base64encode\(file\(', instance_body) is not None,
        "user_data must be base64-encoded: OCI rejects or ignores raw YAML",
    )

    expect(
        "main.tf [instance]",
        re.search(r'availability_domain\s*=\s*element\(\s*data\.oci_identity_availability_domains', instance_body) is not None
        and "var.availability_domain_index" in instance_body,
        "instance AD must come from var.availability_domain_index, element-wrapped so rotation cannot crash the plan",
    )

    # Instance must live in the default subnet and carry the reserved public IP.
    expect(
        "main.tf [instance]",
        re.search(r'subnet_id\s*=\s*local\.subnet_id', instance_body) is not None,
        "instance must be placed in the default subnet via local.subnet_id",
    )

    public_ip_blocks = [
        body
        for btype, labels, body in main_blocks
        if btype == "resource" and labels and labels[0] == "oci_core_public_ip"
    ]
    expect(
        "main.tf",
        len(public_ip_blocks) > 0,
        "must declare an oci_core_public_ip resource to attach a reserved public IP",
    )
    if public_ip_blocks:
        public_ip_body = public_ip_blocks[0]
        expect(
            "main.tf [public_ip]",
            re.search(r'lifetime\s*=\s*"RESERVED"', public_ip_body) is not None,
            'oci_core_public_ip must have lifetime = "RESERVED"',
        )
        expect(
            "main.tf [public_ip]",
            "private_ip_id" in public_ip_body,
            "oci_core_public_ip must set private_ip_id to attach to the instance",
        )
        expect(
            "main.tf [public_ip]",
            re.search(r'private_ip_id\s*=\s*[^\n]*data\.oci_core_private_ips\.mc_primary', public_ip_body) is not None,
            "private_ip_id must reference the instance's primary private IP",
        )

    vnic_attachment_data = [
        body
        for btype, labels, body in main_blocks
        if btype == "data" and labels and labels[0] == "oci_core_vnic_attachments"
    ]
    expect(
        "main.tf",
        len(vnic_attachment_data) > 0,
        "must declare an oci_core_vnic_attachments data source to discover the instance VNIC",
    )

    private_ip_data = [
        body
        for btype, labels, body in main_blocks
        if btype == "data" and labels and labels[0] == "oci_core_private_ips"
    ]
    expect(
        "main.tf",
        len(private_ip_data) > 0,
        "must declare an oci_core_private_ips data source to discover the instance primary private IP",
    )


@group("spending-guards")
def check_spending_guards():
    """Pin every Always Free ceiling as a plan-time validation in the module.

    The tenancy is Pay-As-You-Go, so an over-budget input must fail at plan
    time, not bill. Every way of supplying a value — tfvars, environment
    variable, CLI override — reaches the same variable block, so each of the
    three ceilings (boot volume 200 GB, OCPUs 2, memory 12 GB) is pinned here
    in the same style, and a refactor cannot quietly drop one.
    """
    variables_tf = Path("infra/variables.tf")
    expect("infra/variables.tf", variables_tf.exists(), "infra/variables.tf must exist")
    if not variables_tf.exists():
        return

    blocks = top_level_blocks(variables_tf.read_text())
    ceilings = [
        ("boot_volume_size_in_gbs", 200,
         "the total Always Free block-storage allowance; above it Oracle bills per GB"),
        ("ocpus", 2, "the Always Free compute allowance"),
        ("memory_in_gbs", 12, "the Always Free memory allowance"),
    ]
    for var_name, ceiling, why in ceilings:
        block_body = next(
            (body for btype, labels, body in blocks
             if btype == "variable" and labels == [var_name]),
            "",
        )
        expect(
            f"variables.tf [{var_name}]",
            "validation" in block_body and f"{var_name} <= {ceiling}" in block_body,
            f"{var_name} variable must have a validation block rejecting values "
            f"above {ceiling}: {why}",
        )

    # The boot-volume error message must say why the cap exists: above the
    # 200 GB allowance Oracle bills per GB, and the operator reading a
    # rejected plan needs the reason in the message itself.
    boot_block = next(
        (body for btype, labels, body in blocks
         if btype == "variable" and labels == ["boot_volume_size_in_gbs"]),
        "",
    )
    error_match = re.search(r'error_message\s*=\s*"([^"]+)"', boot_block)
    message = error_match.group(1).lower() if error_match else ""
    expect(
        "variables.tf [boot_volume_size_in_gbs]",
        all(word in message for word in ("bills", "per gb", "200 gb")),
        "the boot-volume validation error message must state that above 200 GB "
        "Oracle bills per GB beyond the Always Free block-storage allowance",
    )


@group("bootstrap")
def check_bootstrap():
    """Verify the first-boot cloud-init document sets up the Minecraft box."""
    cloud_init_path = Path("server/cloud-init.yaml")
    expect("server/cloud-init.yaml", cloud_init_path.exists(),
           "cloud-init document must exist")
    if not cloud_init_path.exists():
        return

    text = cloud_init_path.read_text()
    expect("server/cloud-init.yaml", "#cloud-config" in text,
           "must be a cloud-config document")

    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        expect("server/cloud-init.yaml", False,
               f"must be valid YAML: {exc}")
        return

    expect("server/cloud-init.yaml", isinstance(doc, dict),
           "cloud-config must be a mapping")
    if not isinstance(doc, dict):
        return

    # Dedicated unprivileged minecraft user.
    users = doc.get("users", [])
    user_names = {
        u.get("name") for u in users
        if isinstance(u, dict)
    }
    expect("server/cloud-init.yaml", "minecraft" in user_names,
           "must create a dedicated minecraft user")
    minecraft_user = next(
        (u for u in users if isinstance(u, dict) and u.get("name") == "minecraft"),
        {},
    )
    expect("server/cloud-init.yaml [user]",
           minecraft_user.get("shell") in ("/usr/sbin/nologin", "/bin/false", "/usr/bin/false"),
           "minecraft user must not have an interactive shell")
    expect("server/cloud-init.yaml [user]",
           minecraft_user.get("lock_passwd") is True,
           "minecraft user must have its password locked")

    # Working directory created and owned by minecraft.
    runcmd = doc.get("runcmd", [])
    runcmd_text = "\n".join(str(cmd) for cmd in runcmd)
    expect("server/cloud-init.yaml",
           "mkdir -p /opt/minecraft/paper" in runcmd_text,
           "must create the paper working directory /opt/minecraft/paper")
    expect("server/cloud-init.yaml",
           "chown -R minecraft:minecraft /opt/minecraft" in runcmd_text,
           "must set ownership of the working directory to minecraft:minecraft")

    # Adoptium apt repository and Temurin 25 package.
    expect("server/cloud-init.yaml",
           "packages.adoptium.net" in text,
           "must add the Adoptium apt repository")
    expect("server/cloud-init.yaml",
           "temurin-25-jdk" in text,
           "must install the Temurin 25 JDK package")

    # Boot-failing Java 25 version check, proven by running it: the document's
    # own guard must reject java 21 and accept java 25, so deleting the compare
    # or the exit cannot pass by leaving the words in place.
    guard = re.search(r"JAVA_VERSION=.*?\n\s*fi(?=\n)", runcmd_text, re.S)
    expect("server/cloud-init.yaml", guard is not None,
           "must parse java -version into JAVA_VERSION and fail the boot unless it is 25")
    if guard is not None:
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "java"
            stub.write_text('#!/bin/sh\necho "openjdk version \\"$FAKE_JAVA\\" 2026-01-01" >&2\n')
            stub.chmod(0o755)
            script = Path(tmp) / "guard.sh"
            script.write_text(guard.group(0) + "\n")
            for fake, expected in (("21.0.2", 1), ("25.0.1", 0)):
                env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "FAKE_JAVA": fake}
                result = subprocess.run(
                    ["bash", str(script)], capture_output=True, text=True,
                    env=env, timeout=30,
                )
                expect("server/cloud-init.yaml", result.returncode == expected,
                       f"java -version reporting {fake} must exit {expected}, "
                       f"got {result.returncode}: {result.stderr.strip()[:120]}")

    # Reachability: no ingress rule, so the box must join the tailnet itself on
    # first boot. Access is plain sshd over the tailnet: tailscale SSH denies
    # nonexistent local users with a misleading "policy does not permit" error,
    # and users: suppresses the image default user, so the operator key is
    # installed at user-creation time instead.
    expect("server/cloud-init.yaml",
           re.search(r"tailscale up --authkey", runcmd_text) is not None,
           "must join the tailnet on first boot: there is no other way in")
    expect("server/cloud-init.yaml",
           re.search(r"[- ]name: ubuntu\n", text) is not None
           and "ssh_authorized_keys:" in text,
           "must create the ubuntu operator with the ssh key: image default user is suppressed")

    # Memory-parking JVM flag.
    expect("server/cloud-init.yaml",
           "-XX:+AlwaysPreTouch" in text,
           "must include the -XX:+AlwaysPreTouch JVM flag")


@group("bootstrap-wiring")
def check_bootstrap_wiring():
    """Verify the instance boots from the repository cloud-init and make check reports it."""
    main_tf = Path("infra/main.tf")
    expect("infra/main.tf", main_tf.exists(), "infra/main.tf must exist")
    if main_tf.exists():
        text = main_tf.read_text()
        expect("infra/main.tf",
               '../server/cloud-init.yaml' in text,
               "instance user_data must read server/cloud-init.yaml from the repository")
        expect("infra/main.tf",
               re.search(r'user_data\s*=\s*base64encode\(file\(', text) is not None,
               "user_data must be base64-encoded")
        expect("infra/main.tf",
               re.search(r"tailscale_authkey\s*=\s*var\.tailscale_authkey", text) is not None,
               "instance metadata must carry var.tailscale_authkey for the first-boot join")

    mf = makefile_text()
    expect("Makefile", mf is not None, "Makefile must exist")
    if mf is None:
        return
    check_body = target_body(mf, "check")
    expect("Makefile", check_body, "Makefile must define a check target")
    if not check_body:
        return
    expect("Makefile",
           re.search(r'python3\s+scripts/tests/check\.py\s+bootstrap', check_body) is not None,
           "make check must invoke python3 scripts/tests/check.py bootstrap")


@group("gameconfig")
def check_gameconfig():
    """Verify the game contract files in server/."""
    props_path = Path("server/server.properties")
    flags_path = Path("server/aikar-flags.txt")
    eula_path = Path("server/eula.txt")
    ops_path = Path("server/ops.json")

    expect("server/ops.json", not ops_path.exists(),
           "ops.json must not be present; server admins should not be generated automatically")

    if not props_path.exists():
        expect("server/server.properties", False, "server.properties must exist")
    else:
        text = props_path.read_text()
        props = {}
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                props[key.strip()] = value.strip()

        expect("server/server.properties",
               props.get("view-distance") == "16",
               "view-distance must be 16")
        expect("server/server.properties",
               props.get("max-players") == "4",
               "max-players must be 4")
        server_port = props.get("server-port")
        expect("server/server.properties",
               server_port is not None and server_port != "25565",
               "server-port must be present and not the default 25565")
        expect("server/server.properties",
               bool(props.get("level-name")),
               "level-name must be set explicitly")
        expect("server/server.properties",
               bool(props.get("difficulty")),
               "difficulty must be set explicitly")
        expect("server/server.properties",
               props.get("enable-rcon") == "false",
               "enable-rcon must be false")
        expect("server/server.properties",
               "rcon.password" not in props,
               "rcon.password must not be set")
        expect("server/server.properties",
               props.get("level-seed", "") == "",
               "level-seed must be unset/empty")

    if not flags_path.exists():
        expect("server/aikar-flags.txt", False, "aikar-flags.txt must exist")
    else:
        text = flags_path.read_text()
        # systemd EnvironmentFile contract: exactly one quoted JAVA_OPTS
        # assignment. Paper's unit expands $JAVA_OPTS word by word, so the
        # value must be quoted here and split only at expansion time.
        assignments = [
            line.strip() for line in text.splitlines()
            if line.strip().startswith("JAVA_OPTS")
        ]
        expect("server/aikar-flags.txt",
               len(assignments) == 1,
               f"must contain exactly one JAVA_OPTS assignment, got {len(assignments)}")
        raw = ""
        if len(assignments) == 1:
            line = assignments[0]
            expect("server/aikar-flags.txt",
                   line.startswith("JAVA_OPTS=\"") and line.endswith('"'),
                   f"JAVA_OPTS must be one double-quoted assignment, got {line[:40]!r}...")
            raw = line[len("JAVA_OPTS="):].strip().strip('"')
        flags = [f for f in raw.split() if f]

        xms = [f for f in flags if f.startswith("-Xms")]
        xmx = [f for f in flags if f.startswith("-Xmx")]
        expect("server/aikar-flags.txt",
               len(xms) == 1 and xms[0] == "-Xms4G",
               "must set exactly -Xms4G")
        expect("server/aikar-flags.txt",
               len(xmx) == 1 and xmx[0] == "-Xmx4G",
               "must set exactly -Xmx4G")

        aikar_flags = [
            "-XX:+UseG1GC",
            "-XX:+ParallelRefProcEnabled",
            "-XX:MaxGCPauseMillis=200",
            "-XX:+UnlockExperimentalVMOptions",
            "-XX:+DisableExplicitGC",
            "-XX:+AlwaysPreTouch",
            "-XX:G1NewSizePercent=30",
            "-XX:G1MaxNewSizePercent=40",
            "-XX:G1HeapRegionSize=8M",
            "-XX:G1ReservePercent=20",
            "-XX:G1HeapWastePercent=5",
            "-XX:G1MixedGCCountTarget=4",
            "-XX:InitiatingHeapOccupancyPercent=15",
            "-XX:G1MixedGCLiveThresholdPercent=90",
            "-XX:G1RSetUpdatingPauseTimePercent=5",
            "-XX:SurvivorRatio=32",
            "-XX:+PerfDisableSharedMem",
            "-XX:MaxTenuringThreshold=1",
            "-Dusing.aikars.flags=https://mcflags.emc.gs",
            "-Daikars.new.flags=true",
        ]
        # Exact set, not a subset: a partially copied Aikar set would tune GC
        # differently while still looking green.
        for flag in aikar_flags:
            expect("server/aikar-flags.txt",
                   flags.count(flag) == 1,
                   f"must include Aikar flag {flag} exactly once")
        expect("server/aikar-flags.txt",
               set(flags) <= set(aikar_flags) | {"-Xms4G", "-Xmx4G"},
               f"must contain no flags beyond the pinned Aikar set; unexpected: "
               f"{sorted(set(flags) - set(aikar_flags) - {'-Xms4G', '-Xmx4G'})}")

    if not eula_path.exists():
        expect("server/eula.txt", False, "eula.txt must exist")
    else:
        eula = {}
        for line in eula_path.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or "=" not in line:
                continue
            key, value = line.split("=", 1)
            eula[key.strip()] = value.strip()
        # Parsed, not substring-matched: the comment line mentions eula=true too.
        expect("server/eula.txt",
               eula.get("eula") == "true",
               f'eula must be set to true, got {eula.get("eula")!r}')


@group("gameconfig-plugins")
def check_gameconfig_plugins():
    """Verify the pinned plugin list in server/plugins.json."""
    plugins_path = Path("server/plugins.json")
    if not plugins_path.exists():
        expect("server/plugins.json", False, "plugins.json must exist")
        return

    try:
        doc = json.loads(plugins_path.read_text())
    except json.JSONDecodeError as exc:
        expect("server/plugins.json", False, f"must be valid JSON: {exc}")
        return

    expect("server/plugins.json", isinstance(doc, dict), "plugins.json must be a JSON object")
    if not isinstance(doc, dict):
        return

    expect("server/plugins.json",
           doc.get("schema_version") is not None,
           "must declare schema_version")
    expect("server/plugins.json",
           doc.get("platform") == "paper",
           'platform must be "paper"')

    plugins = doc.get("plugins", [])
    expect("server/plugins.json", isinstance(plugins, list), "plugins must be an array")
    if not isinstance(plugins, list):
        return

    # spark is deliberately absent: Paper bundles the profiler, so pinning a
    # second copy would load none of it ("will not be loaded as this server
    # bundles the spark profiler"). LuckTAB is the fifth reviewed plugin
    # (pinned by the lucktab group), Sleep the sixth (sleepvote group) and
    # DiscordSRV the seventh (discord group); each decision is pinned in all
    # three places by its own group.
    required_names = {"CoreProtect", "LuckPerms", "EssentialsX", "Chunky", "LuckTAB", "Sleep", "DiscordSRV"}
    seen = set()
    for entry in plugins:
        if not isinstance(entry, dict):
            expect("server/plugins.json", False, "each plugin entry must be an object")
            continue
        name = entry.get("name")
        version = entry.get("version")
        url = entry.get("url")
        sha256 = entry.get("sha256")
        expect("server/plugins.json",
               isinstance(name, str) and name,
               "each plugin entry must have a non-empty name")
        expect("server/plugins.json",
               isinstance(version, str) and version,
               "each plugin entry must have a non-empty pinned version")
        expect("server/plugins.json",
               isinstance(url, str) and url.startswith("https://") and url.endswith(".jar"),
               "each plugin entry must have an https URL ending in .jar")
        expect("server/plugins.json",
               isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256) is not None,
               f"every entry needs the sha256 of its exact jar (download flow verifies it); {name} has {sha256!r}")
        if isinstance(name, str) and name:
            seen.add(name)
        if isinstance(url, str) and url and isinstance(version, str) and version:
            # The artifact name, not the whole URL: a substring match would let
            # 5.4.14 pass against ...-5.4.145.jar.
            filename = url.rsplit("/", 1)[-1]
            expect("server/plugins.json",
                   re.search(rf"(?<!\d){re.escape(version)}(?!\d)", filename) is not None,
                   f"URL for {name} must name version {version} in the artifact, got {filename}")
            for marker in ("latest", "lastSuccessful", "SNAPSHOT"):
                expect("server/plugins.json",
                       marker not in url,
                       f"URL for {name} must not contain floating marker {marker!r}")
            for token in ("linux-x64", "amd64", "windows", "darwin"):
                expect("server/plugins.json",
                       token not in url,
                       f"URL for {name} must not contain architecture-specific token {token!r}")

    expect("server/plugins.json",
           len(plugins) == len(required_names),
           f"plugin list must have exactly {len(required_names)} entries, got {len(plugins)}")
    expect("server/plugins.json",
           len(seen) == len(plugins),
           "each plugin must be listed exactly once; duplicate names would be installed twice")
    expect("server/plugins.json",
           seen == required_names,
           f"plugin list must contain exactly {sorted(required_names)}, got {sorted(seen)}")


@group("units")
def check_units():
    """Verify the systemd unit for Paper."""
    cloud_init_path = Path("server/cloud-init.yaml")
    paper_service_path = Path("server/paper.service")

    expect("server/paper.service", paper_service_path.exists(),
           "paper.service unit file must exist")

    expect("server/cloud-init.yaml", cloud_init_path.exists(),
           "cloud-init document must exist")
    if not cloud_init_path.exists():
        return

    text = cloud_init_path.read_text()
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        expect("server/cloud-init.yaml", False,
               f"must be valid YAML: {exc}")
        return

    if not isinstance(doc, dict):
        expect("server/cloud-init.yaml", False,
               "cloud-config must be a mapping")
        return

    write_files = doc.get("write_files", [])
    runcmd = doc.get("runcmd", [])
    runcmd_text = "\n".join(str(cmd) for cmd in runcmd)

    # Every installed file must be a byte-identical copy of its repository
    # counterpart: the box boots the reviewed units and config, or nothing.
    installed = {
        entry.get("path"): entry.get("content")
        for entry in write_files
        if isinstance(entry, dict)
    }
    for path, content in installed.items():
        source = Path("server") / Path(str(path)).name
        expect("server/cloud-init.yaml",
               source.exists(),
               f"installs {path} but server/{source.name} does not exist in the repository")
        if source.exists():
            expect("server/cloud-init.yaml",
                   content == source.read_text(),
                   f"installed copy of {source} differs from the repository file")
    for source in sorted(Path("server").iterdir()):
        if source.name == "cloud-init.yaml" or not source.is_file():
            continue
        expect("server/cloud-init.yaml",
               any(str(path).endswith("/" + source.name) for path in installed),
               f"server/{source.name} is never installed by first boot")

    expect("server/cloud-init.yaml",
           "systemctl daemon-reload" in runcmd_text,
           "must run systemctl daemon-reload after installing units")
    expect("server/cloud-init.yaml",
           "systemctl enable paper.service" in runcmd_text,
           "must enable paper.service so it starts at boot")
    expect("server/cloud-init.yaml",
           re.search(r"systemctl (?:start|restart) paper\.service", runcmd_text) is not None,
           "must start paper.service on first boot")

    if not paper_service_path.exists():
        return
    paper_text = paper_service_path.read_text()

    # Parse the unit into sections for easy inspection.
    sections = _parse_ini_sections(paper_text)

    expect("server/paper.service",
           "Unit" in sections and "Service" in sections and "Install" in sections,
           "must contain [Unit], [Service] and [Install] sections")
    if "Service" in sections:
        svc = sections["Service"]
        expect("server/paper.service",
               svc.get("User") == "minecraft",
               "Service must run as User=minecraft")
        expect("server/paper.service",
               svc.get("WorkingDirectory") == "/opt/minecraft/paper",
               "Service must set WorkingDirectory=/opt/minecraft/paper")
        env_file = svc.get("EnvironmentFile")
        expect("server/paper.service",
               env_file == "/opt/minecraft/paper/aikar-flags.txt",
               f"Service must load EnvironmentFile=/opt/minecraft/paper/aikar-flags.txt, got {env_file!r}")
        exec_start = svc.get("ExecStart", "")
        # systemd splits $VAR into one word per flag; ${VAR} would pass the whole
        # flag string to Java as a single argument.
        expect("server/paper.service",
               "$JAVA_OPTS" in exec_start and "${JAVA_OPTS}" not in exec_start,
               f"ExecStart must expand $JAVA_OPTS (not ${{JAVA_OPTS}}), got {exec_start!r}")
        expect("server/paper.service",
               "-jar paper-server.jar nogui" in exec_start,
               f"ExecStart must run the installed jar with nogui, got {exec_start!r}")
        expect("server/paper.service",
               svc.get("Restart") == "always",
               "Service must use Restart=always")
        restart_sec = svc.get("RestartSec")
        try:
            restart_sec_ok = restart_sec is not None and float(restart_sec) > 0
        except (TypeError, ValueError):
            restart_sec_ok = False
        expect("server/paper.service",
               restart_sec_ok,
               f"Service must set a non-zero RestartSec, got {restart_sec!r}")
        timeout = svc.get("TimeoutStopSec")
        try:
            timeout_ok = timeout is not None and float(timeout) >= 60
        except (TypeError, ValueError):
            timeout_ok = False
        expect("server/paper.service",
               timeout_ok,
               f"Service must set TimeoutStopSec high enough for JVM save (>= 60), got {timeout!r}")
    if "Unit" in sections:
        unit = sections["Unit"]
        after = unit.get("After", "")
        expect("server/paper.service",
               "network-online.target" in after,
               f"Unit must be ordered After=network-online.target, got After={after!r}")
        wants = unit.get("Wants", "")
        expect("server/paper.service",
               "network-online.target" in wants,
               f"Unit must want network-online.target, got Wants={wants!r}")
    if "Install" in sections:
        install = sections["Install"]
        expect("server/paper.service",
               install.get("WantedBy") == "multi-user.target",
               "Install must set WantedBy=multi-user.target")

    # The jar the unit runs must be a pinned, verifiable artifact: an unpinned
    # Paper download makes "the same box" untrue on the next rebuild.
    paper_pin_path = Path("server/paper.json")
    expect("server/paper.json", paper_pin_path.exists(),
           "paper.json must pin the Paper build the unit runs")
    if paper_pin_path.exists():
        try:
            pin = json.loads(paper_pin_path.read_text())
        except json.JSONDecodeError as exc:
            expect("server/paper.json", False, f"must be valid JSON: {exc}")
            pin = None
        if isinstance(pin, dict):
            version = pin.get("version")
            build = pin.get("build")
            url = pin.get("url")
            sha256 = pin.get("sha256")
            expect("server/paper.json",
                   isinstance(version, str) and isinstance(build, int),
                   f"must pin a version and an integer build, got {version!r}/{build!r}")
            expect("server/paper.json",
                   isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256) is not None,
                   f"must pin the sha256 of the jar, got {sha256!r}")
            expect("server/paper.json",
                   isinstance(url, str) and url.startswith("https://") and url.endswith(".jar"),
                   f"must pin an https .jar URL, got {url!r}")
            if isinstance(url, str) and isinstance(version, str) and isinstance(build, int):
                expect("server/paper.json",
                       url.rsplit("/", 1)[-1] == f"paper-{version}-{build}.jar",
                       f"URL must name build paper-{version}-{build}.jar, got {url.rsplit('/', 1)[-1]}")
            if isinstance(url, str) and isinstance(sha256, str):
                expect("server/paper.json",
                       sha256 in url,
                       "URL must be content-addressed by the same sha256, so the pin cannot point elsewhere")

@group("compat")
def check_compat():
    """Prove the server version and the pinned plugins agree with each other.

    Offline it checks the repository's own claim: the plugin list records the
    Minecraft version it was assembled for, and that must be the Paper build the
    box runs. With CHECK_NETWORK=1 it also downloads every pin, compares its
    sha256, and asks Modrinth whether the pinned artifact still declares that
    version - the difference between "pinned" and "pinned and still true".
    """
    paper_path = Path("server/paper.json")
    plugins_path = Path("server/plugins.json")
    expect("server/paper.json", paper_path.exists(), "paper.json must exist")
    expect("server/plugins.json", plugins_path.exists(), "plugins.json must exist")
    if not (paper_path.exists() and plugins_path.exists()):
        return

    try:
        paper = json.loads(paper_path.read_text())
        manifest = json.loads(plugins_path.read_text())
    except json.JSONDecodeError as exc:
        expect("server/", False, f"pin files must be valid JSON: {exc}")
        return

    paper_version = paper.get("version")
    declared = manifest.get("minecraft")
    # Bumping one file without re-validating the other is how a box ends up on
    # a server version its plugins never claimed to support.
    expect("server/plugins.json",
           declared == paper_version,
           f"plugins.json must record the Minecraft version it was pinned for "
           f"(paper.json says {paper_version!r}, plugins.json says {declared!r})")

    # The runtime claim, proven by running the bootstrap's own gate against a
    # fake journal: the box must not report success when Paper never came up or
    # a plugin failed, since upstream metadata is only advisory.
    cloud_init = Path("server/cloud-init.yaml")
    expect("server/cloud-init.yaml", cloud_init.exists(), "cloud-init document must exist")
    if cloud_init.exists():
        try:
            doc = yaml.safe_load(cloud_init.read_text())
        except yaml.YAMLError as exc:
            expect("server/cloud-init.yaml", False, f"must be valid YAML: {exc}")
            doc = None
        runcmd = doc.get("runcmd", []) if isinstance(doc, dict) else []
        gate = str(runcmd[-1]) if runcmd else ""
        expect("server/cloud-init.yaml",
               "journalctl -u paper.service" in gate and "Done (" in gate,
               "first boot must wait for Paper to report Done ( before claiming success")
        expect("server/cloud-init.yaml",
               "Could not load" in gate and "Error occurred while enabling" in gate,
               "first boot must fail when a plugin fails to load or enable")
        if "Done (" in gate:
            cases = [
                ("[INFO]: Done (17.9s)! For help, type \"help\"\n", 0),
                ("[INFO]: Starting minecraft server version 26.1.2\n", 1),
                ("[INFO]: Done (17.9s)!\n[ERROR]: Could not load 'plugins/Chunky.jar'\n", 1),
                ("[INFO]: Done (17.9s)!\n[ERROR]: Error occurred while enabling CoreProtect v24.1\n", 1),
            ]
            with tempfile.TemporaryDirectory() as tmp:
                stubs = Path(tmp)
                (stubs / "journalctl").write_text('#!/bin/sh\ncat "$FAKE_LOG"\n')
                (stubs / "sleep").write_text("#!/bin/sh\nexit 0\n")
                for name in ("journalctl", "sleep"):
                    (stubs / name).chmod(0o755)
                script = stubs / "gate.sh"
                script.write_text(gate + "\n")
                for fake_log, expected in cases:
                    log = stubs / "journal.log"
                    log.write_text(fake_log)
                    env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "FAKE_LOG": str(log)}
                    result = subprocess.run(
                        ["bash", str(script)], capture_output=True, text=True,
                        env=env, timeout=120,
                    )
                    expect("server/cloud-init.yaml",
                           result.returncode == expected,
                           f"boot gate must exit {expected} for {fake_log.splitlines()[-1][:50]!r}, "
                           f"got {result.returncode}: {(result.stderr or result.stdout).strip()[:120]}")

    if os.environ.get("CHECK_NETWORK") != "1":
        return

    import urllib.request

    def fetch(url):
        request = urllib.request.Request(url, headers={"User-Agent": "mc-server-bootstrap"})
        return urllib.request.urlopen(request, timeout=120).read()

    pins = [(paper.get("name", "Paper"), paper)] + [
        (entry.get("name"), entry)
        for entry in manifest.get("plugins", [])
        if isinstance(entry, dict)
    ]
    for name, pin in pins:
        url = pin.get("url") or ""
        try:
            data = fetch(url)
        except Exception as exc:  # noqa: BLE001 - any failure is the finding
            expect("server/", False, f"{name}: cannot download {url}: {exc}")
            continue
        digest = hashlib.sha256(data).hexdigest()
        expect("server/",
               digest == pin.get("sha256"),
               f"{name}: downloaded sha256 {digest} != pinned {pin.get('sha256')}")
        artifact = url.rsplit("/", 1)[-1]
        expect("server/",
               data[:2] == b"PK",
               f"{name}: {artifact} is not a jar")

        # Modrinth URLs carry the immutable version id, so its metadata is the
        # authority on which Minecraft versions this exact artifact supports.
        version_id = re.search(r"cdn\.modrinth\.com/data/[^/]+/versions/([^/]+)/", url)
        if not version_id:
            print(f"  note: {name} is not Modrinth-hosted; game-version support not checked")
            continue
        try:
            meta = json.loads(fetch(f"https://api.modrinth.com/v2/version/{version_id.group(1)}"))
        except Exception as exc:  # noqa: BLE001
            expect("server/", False, f"{name}: cannot read Modrinth metadata: {exc}")
            continue
        expect("server/",
               declared in meta.get("game_versions", []),
               f"{name} {meta.get('version_number')} does not declare Minecraft {declared}; "
               f"it supports {sorted(meta.get('game_versions', []))[-3:]}")
        expect("server/",
               str(pin.get("version")) in str(meta.get("version_number")),
               f"{name}: pinned version {pin.get('version')} != Modrinth {meta.get('version_number')}")


@group("units-lint")
def check_units_lint():
    """Reject non-systemd syntax and paths the bootstrap does not create."""
    paper_service_path = Path("server/paper.service")
    cloud_init_path = Path("server/cloud-init.yaml")

    expect("server/paper.service", paper_service_path.exists(),
           "paper.service unit file must exist")
    expect("server/cloud-init.yaml", cloud_init_path.exists(),
           "cloud-init document must exist")
    if not (paper_service_path.exists() and cloud_init_path.exists()):
        return

    allowed_directives = {
        "Unit": {
            "Description", "Documentation", "After", "Wants", "Requires",
            "Before", "Conflicts", "OnFailure", "BindsTo", "PartOf",
            "OnFailureJobMode", "IgnoreOnIsolate", "StopWhenUnneeded",
            "RefuseManualStart", "RefuseManualStop", "AllowIsolate",
            "DefaultDependencies", "CollectMode", "FailureAction",
            "SuccessAction", "RebootArgument", "SourcePath",
        },
        "Service": {
            "Type", "ExecStart", "ExecStartPre", "ExecStartPost",
            "ExecReload", "ExecStop", "ExecStopPost", "Restart",
            "RestartSec", "TimeoutStartSec", "TimeoutStopSec",
            "TimeoutSec", "User", "Group", "WorkingDirectory",
            "Environment", "EnvironmentFile", "StandardInput",
            "StandardOutput", "StandardError", "Nice", "KillMode",
            "KillSignal", "SendSIGKILL", "WatchdogSec", "RemainAfterExit",
            "PIDFile", "BusName", "NotifyAccess", "OOMScoreAdjust",
            "PrivateTmp", "ProtectSystem", "ProtectHome", "NoNewPrivileges",
            "AmbientCapabilities", "LimitNOFILE", "LimitNPROC", "LimitAS",
            "LimitRSS", "LimitCPU", "LimitFSIZE", "LimitDATA", "LimitSTACK",
            "LimitCORE", "LimitMEMLOCK", "LimitMSGQUEUE", "LimitNICE",
            "LimitRTPRIO", "LimitRTTIME",
        },
        "Install": {
            "WantedBy", "RequiredBy", "Also", "DefaultInstance", "Alias",
        },
    }

    sections = {
        "server/paper.service": _parse_ini_sections(paper_service_path.read_text()),
    }

    # Binaries the base image need not ship: first boot must install the package.
    # They are exempt from the "created by the bootstrap" path scan below.
    package_binaries = {"/usr/bin/screen": "screen"}

    for file_name, parsed in sections.items():
        for section_name, directives in parsed.items():
            if section_name not in allowed_directives:
                expect(file_name, False,
                       f"unknown section [{section_name}]")
                continue
            allowed = allowed_directives[section_name]
            for key in directives:
                expect(file_name, key in allowed,
                       f"directive {key} is not a known systemd directive in [{section_name}]")

    # Let systemd judge what the allowlist cannot (bad values, bad expansions).
    # "Command X is not executable" only says this machine lacks the binary; the
    # box-level answer is the bootstrap, so those lines are checked there instead.
    if shutil.which("systemd-analyze"):
        result = subprocess.run(
            ["systemd-analyze", "verify", *sections],
            capture_output=True, text=True, timeout=120,
        )
        missing = re.findall(
            r"^(\S+\.service): Command (\S+) is not executable", result.stderr, re.M)
        unexpected = [binary for _, binary in missing if binary not in package_binaries]
        expect("server/", not unexpected,
               f"units run binaries the base image may not ship: {unexpected}")
        other = "\n".join(
            line for line in result.stderr.splitlines()
            if line.strip() and "is not executable" not in line
        )
        expect("server/",
               result.returncode == 0 or bool(missing),
               f"systemd-analyze verify rejected the units: "
               f"{(other or result.stdout).strip()[:300]}")
    # Every absolute path referenced by either unit must be created by the bootstrap.
    text = cloud_init_path.read_text()
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        expect("server/cloud-init.yaml", False,
               f"must be valid YAML: {exc}")
        return

    if not isinstance(doc, dict):
        expect("server/cloud-init.yaml", False, "cloud-config must be a mapping")
        return

    write_files = doc.get("write_files", [])
    runcmd = doc.get("runcmd", [])
    runcmd_text = "\n".join(str(cmd) for cmd in runcmd)

    for binary, package in package_binaries.items():
        expect("server/cloud-init.yaml",
               re.search(rf"apt-get install -y[^\n]*\b{re.escape(package)}\b", runcmd_text) is not None,
               f"first boot must install {package}: the units run {binary}")

    bootstrap_paths = set()
    for entry in write_files:
        if isinstance(entry, dict):
            path = entry.get("path")
            if path:
                bootstrap_paths.add(path)
                bootstrap_paths.add(os.path.dirname(path))
    # Directories created by runcmd count too.
    for cmd in runcmd:
        for match in re.finditer(r"mkdir\s+-p\s+(\S+)", str(cmd)):
            bootstrap_paths.add(match.group(1))
            bootstrap_paths.add(os.path.dirname(match.group(1)))
    # Artifacts the bootstrap downloads count as installed: absolute .jar paths
    # written by runcmd (the Paper jar and every plugin jar).
    for match in re.finditer(r"(/opt/[\w./-]+\.jar)", runcmd_text):
        bootstrap_paths.add(match.group(1))

    # The jar the unit runs is a relative WorkingDirectory path, so resolve it
    # there before asking whether the bootstrap ever installs it.
    paper_svc = sections.get("server/paper.service", {}).get("Service", {})
    workdir = paper_svc.get("WorkingDirectory", "")
    exec_args = paper_svc.get("ExecStart", "").split()
    jar_args = [
        arg for arg in exec_args
        if arg.endswith(".jar") and not arg.startswith("/")
    ]
    expect("server/paper.service", len(jar_args) == 1,
           f"ExecStart must name exactly one jar, got {jar_args}")
    for jar in jar_args:
        resolved = os.path.normpath(os.path.join(workdir, jar))
        expect("server/paper.service",
               resolved in bootstrap_paths,
               f"jar {jar!r} resolves to {resolved!r}, which server/cloud-init.yaml never installs")
    # A download that is not verified is not a pin.
    expect("server/cloud-init.yaml",
           "hashlib.sha256" in runcmd_text and "SystemExit" in runcmd_text,
           "the artifact download must verify sha256 and fail the boot on a mismatch")
    download_at = runcmd_text.find("paper-server.jar")
    start_at = min(
        [
            i for i in (
                runcmd_text.find("systemctl start paper.service"),
                runcmd_text.find("systemctl restart paper.service"),
            )
            if i >= 0
        ] or [-1]
    )
    expect("server/cloud-init.yaml",
           download_at >= 0 and start_at >= 0 and download_at < start_at,
           "the Paper jar must be installed before the unit is started: first boot has no jar otherwise")

    path_pattern = re.compile(r"(/(?:[a-zA-Z0-9_.\-]+/?)+)")
    for file_name, parsed in sections.items():
        for section_name, directives in parsed.items():
            for key, value in directives.items():
                if value is None:
                    continue
                for match in path_pattern.finditer(str(value)):
                    path = match.group(1).rstrip("/")
                    if not path.startswith("/"):
                        continue
                    # systemd special targets and binaries are fine.
                    if path in {
                        "/bin/sh", "/usr/bin/sh", "/bin/bash", "/usr/bin/bash",
                        "/usr/bin/java", "/usr/bin/nice", "/bin/nice",
                        "/usr/bin/env", "/bin/true", "/usr/bin/true",
                        "/usr/bin/python3", "/bin/python3",
                        "/dev/null", "/dev/zero", "/dev/urandom",
                    } | set(package_binaries) or path.endswith(".target"):
                        continue
                    expect(file_name,
                           path in bootstrap_paths,
                           f"path {path!r} referenced by {key} is not created by server/cloud-init.yaml")


def _parse_ini_sections(text):
    """Parse simple INI-style unit sections into {section: {key: value}}."""
    sections = {}
    current = None
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        section_match = re.match(r"^\[(\w+)\]\s*$", line)
        if section_match:
            current = section_match.group(1)
            sections.setdefault(current, {})
            continue
        if current is None:
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            sections[current][key.strip()] = value.strip()
    return sections


@group("deploy")
def check_deploy():
    """Verify the deploy script dry-run prints safe rsync + restart commands."""
    deploy_script = Path("scripts/deploy.sh")
    expect("scripts/deploy.sh", deploy_script.exists(), "scripts/deploy.sh must exist")
    if not deploy_script.exists():
        return

    paper_service_path = Path("server/paper.service")
    expect("server/paper.service", paper_service_path.exists(), "server/paper.service must exist")
    if not paper_service_path.exists():
        return
    service_name = paper_service_path.name

    env = {**os.environ, "DRY_RUN": "1", "DEPLOY_HOST": "mc-box.tailnet.ts.net"}
    result = subprocess.run(
        ["bash", str(deploy_script)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    output = result.stdout + result.stderr

    expect("scripts/deploy.sh [dry-run]",
           result.returncode == 0,
           f"dry-run must exit 0, got {result.returncode}: {output[:300]!r}")
    expect("scripts/deploy.sh [dry-run]",
           re.search(r"ssh\s+.*" + re.escape("mc-box.tailnet.ts.net") + r".*echo", output) is not None,
           "dry-run must print the reachability ssh command")
    expect("scripts/deploy.sh [dry-run]",
           re.search(r"rsync\s+.*server[/]?\s+", output) is not None,
           "dry-run must print an rsync command copying the local server/ directory")
    expect("scripts/deploy.sh [dry-run]",
           re.search(r"rsync\s+.*" + re.escape("mc-box.tailnet.ts.net") + r".*:/opt/minecraft/paper", output) is not None,
           "dry-run must print an rsync command targeting the remote working directory on DEPLOY_HOST")
    expect("scripts/deploy.sh [dry-run]",
           re.search(rf"systemctl\s+restart\s+({re.escape(service_name)}|paper)", output) is not None,
           "dry-run must print an ssh command that restarts the paper service")
    expect("scripts/deploy.sh [dry-run]",
           re.search(rf"systemctl\s+status\s+({re.escape(service_name)}|paper)", output) is not None,
           "dry-run must print a service-state query for the paper unit")
    expect("scripts/deploy.sh [dry-run]",
           re.search(r"rsync\s+.*:/etc/systemd/system", output) is not None,
           "dry-run must print the rsync that installs the units into /etc/systemd/system")
    expect("scripts/deploy.sh [dry-run]",
           "-u minecraft python3 - < scripts/install_plugins.py" in output,
           "dry-run must print the hash-checked plugin installer step")
    expect("scripts/deploy.sh [dry-run]",
           "daemon-reload" in output,
           "dry-run must print the daemon-reload the unit install needs")
    expect("scripts/deploy.sh [dry-run]",
           "sudo -n" in output,
           "dry-run must show the non-interactive sudo the box requires")
    expect("scripts/deploy.sh [dry-run]",
           "--delete" not in output,
           "dry-run must not contain a --delete rsync flag")
    expect("scripts/deploy.sh [dry-run]",
           "rm -rf" not in output,
           "dry-run must not contain an rm -rf command")


@group("plugin-installer")
def check_plugin_installer():
    """Install pinned plugin bytes, skip matching jars, and preserve jars on bad downloads."""
    path = Path("scripts/install_plugins.py")
    expect(str(path), path.exists(), "plugin installer must exist")
    if not path.exists():
        return

    namespace = runpy.run_path(str(path))
    install = namespace["install_plugins"]
    payload = b"reviewed plugin jar"
    sha256 = hashlib.sha256(payload).hexdigest()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "plugins.json").write_text(json.dumps({"plugins": [{
            "name": "LuckTAB", "version": "3.0.0",
            "url": "https://example.test/LuckTAB.jar", "sha256": sha256,
        }]}))
        downloads = []
        install(base, lambda url: downloads.append(url) or payload)
        jar = base / "plugins" / "LuckTAB.jar"
        expect("scripts/install_plugins.py", jar.read_bytes() == payload,
               "must install the downloaded jar after its hash matches")

        def unexpected_download(_url):
            raise AssertionError("unexpected download")

        install(base, unexpected_download)
        expect("scripts/install_plugins.py", len(downloads) == 1,
               "must skip downloading a jar whose hash already matches")

        jar.write_bytes(b"old jar")
        failure = ""
        try:
            install(base, lambda _url: b"tampered jar")
        except SystemExit as exc:
            failure = str(exc)
        expect("scripts/install_plugins.py", "sha256" in failure,
               "must reject a download whose content hash does not match the pin")
        expect("scripts/install_plugins.py", jar.read_bytes() == b"old jar",
               "must preserve the existing jar when a download fails verification")


@group("deploy-run")
def check_deploy_run():
    """Drive the real deploy path with fake ssh/rsync and check what it does.

    The dry run shows intent; this proves the operator path actually installs
    units, restarts, and still reports the outcome when the restart fails.
    """
    deploy_script = Path("scripts/deploy.sh")
    service_name = "paper.service"
    expect("scripts/deploy.sh", deploy_script.exists(), "scripts/deploy.sh must exist")
    if not deploy_script.exists():
        return

    with tempfile.TemporaryDirectory() as tmp:
        stubs = Path(tmp) / "bin"
        stubs.mkdir()
        calls = Path(tmp) / "calls.log"
        (stubs / "ssh").write_text(
            "#!/bin/sh\n"
            'echo "ssh $*" >> "$CALL_LOG"\n'
            'case "$*" in\n'
            '  *"systemctl status"*) echo "Active: active (running)";;\n'
            '  *"sudo -n true"*) if [ "${FAKE_NO_SUDO:-0}" = 1 ]; then\n'
            '      echo "sudo: a password is required" >&2; exit 1; fi;;\n'
            '  *"systemctl restart"*) if [ "${FAKE_RESTART_FAIL:-0}" = 1 ]; then\n'
            '      echo "Job for paper.service failed" >&2; exit 1; fi;;\n'
            "esac\n"
            "exit 0\n"
        )
        (stubs / "rsync").write_text(
            "#!/bin/sh\n"
            'echo "rsync $*" >> "$CALL_LOG"\n'
            'echo "aikar-flags.txt"\n'
        )
        for name in ("ssh", "rsync"):
            (stubs / name).chmod(0o755)

        def run(command, **overrides):
            calls.write_text("")
            env = {
                **os.environ,
                "PATH": f"{stubs}:{os.environ['PATH']}",
                "CALL_LOG": str(calls),
                "DEPLOY_HOST": "mc-box.tailnet.ts.net",
                "DEPLOY_USER": "ops",
                "DRY_RUN": "0",
                **overrides,
            }
            result = subprocess.run(
                command, capture_output=True, text=True, env=env, timeout=120,
            )
            lines = [line for line in calls.read_text().splitlines() if line]
            return result, result.stdout + result.stderr, lines

        result, output, calls_made = run(["bash", str(deploy_script)])
        expect("scripts/deploy.sh [run]",
               result.returncode == 0,
               f"deploy must succeed against a healthy host, got {result.returncode}: {output[:300]!r}")

        def index(predicate):
            for i, line in enumerate(calls_made):
                if predicate(line):
                    return i
            return -1

        steps = {
            "reachability": index(lambda l: l.startswith("ssh") and "echo OK" in l),
            "sudo check": index(lambda l: l.startswith("ssh") and "sudo -n true" in l),
            "config rsync": index(lambda l: l.startswith("rsync") and ":/opt/minecraft/paper" in l),
            "unit rsync": index(lambda l: l.startswith("rsync") and ":/etc/systemd/system" in l),
            "plugin install": index(lambda l: l.startswith("ssh") and "sudo -n -u minecraft python3 -" in l),
            "daemon-reload": index(lambda l: "daemon-reload" in l),
            "restart": index(lambda l: "systemctl restart" in l),
            "status": index(lambda l: "systemctl status" in l),
        }
        for name, position in steps.items():
            expect("scripts/deploy.sh [run]", position >= 0,
                   f"deploy must actually run the {name} step; calls were {calls_made}")

        ordering = [steps[name] for name in ("reachability", "sudo check", "config rsync",
                                            "unit rsync", "plugin install", "daemon-reload",
                                            "restart", "status")]
        expect("scripts/deploy.sh [run]",
               ordering == sorted(ordering),
               f"deploy steps must run in order, got {ordering}")

        config_line = calls_made[steps["config rsync"]] if steps["config rsync"] >= 0 else ""
        expect("scripts/deploy.sh [run]",
               "--rsync-path=sudo -n rsync" in config_line,
               f"config rsync must write as root on the box, got {config_line!r}")
        expect("scripts/deploy.sh [run]",
               "--chown=minecraft:minecraft" in config_line,
               f"config files must land owned by minecraft, got {config_line!r}")
        for excluded in ("cloud-init.yaml", "*.service"):
            expect("scripts/deploy.sh [run]",
                   excluded in config_line,
                   f"config rsync must exclude {excluded}, got {config_line!r}")
        unit_line = calls_made[steps["unit rsync"]] if steps["unit rsync"] >= 0 else ""
        expect("scripts/deploy.sh [run]",
               "--chown=root:root" in unit_line,
               f"units must land root-owned, got {unit_line!r}")

        # Relay is over the tailnet host, not the world.
        expect("scripts/deploy.sh [run]",
               all("mc-box.tailnet.ts.net" in line for line in calls_made),
               f"every remote command must target DEPLOY_HOST, got {calls_made}")

        # A restart that fails must still show the changed files and the state.
        result, output, _ = run(["bash", str(deploy_script)], FAKE_RESTART_FAIL="1")
        expect("scripts/deploy.sh [run]",
               result.returncode != 0,
               "deploy must exit nonzero when the service fails to restart")
        for marker in ("--- changed files ---", "aikar-flags.txt", "--- service state ---", "Active:"):
            expect("scripts/deploy.sh [run]",
                   marker in output,
                   f"a failed restart must still report {marker!r}; output was {output[:300]!r}")

        # No passwordless sudo: stop before touching the box.
        result, output, calls_made = run(["bash", str(deploy_script)], FAKE_NO_SUDO="1")
        expect("scripts/deploy.sh [run]",
               result.returncode != 0,
               "deploy must exit nonzero without passwordless sudo")
        expect("scripts/deploy.sh [run]",
               "passwordless sudo" in output,
               f"deploy must name the missing sudo, got {output[:200]!r}")
        expect("scripts/deploy.sh [run]",
               not any(line.startswith("rsync") for line in calls_made),
               f"deploy must not copy anything without sudo, got {calls_made}")

        # No second source of truth: an override cannot deploy to a directory
        # the unit does not read, which would silently restart old config.
        result, output, calls_made = run(["bash", str(deploy_script)], REMOTE_DIR="/srv/paper")
        expect("scripts/deploy.sh [run]",
               any(line.startswith("rsync") and ":/opt/minecraft/paper" in line for line in calls_made),
               f"REMOTE_DIR must not override the unit's WorkingDirectory, got {calls_made}")

        # `make ssh` opens a shell; it must never deploy. The Makefile loads
        # .env, whose DEPLOY_HOST overrides this harness value, so honor it.
        result, output, calls_made = run(["make", "ssh"])
        active_host = "mc-box.tailnet.ts.net"
        if Path(".env").exists():
            m = re.search(r"^export DEPLOY_HOST=(\S+)", Path(".env").read_text(), re.M)
            if m:
                active_host = m.group(1)
        expect("Makefile [ssh]",
               result.returncode == 0,
               f"make ssh must exit 0 against a healthy host, got {result.returncode}: {output[:200]!r}")
        expect("Makefile [ssh]",
               any(line.startswith("ssh") and "-t" in line and f"ops@{active_host}" in line
                   for line in calls_made),
               f"make ssh must open an ssh shell on DEPLOY_HOST, got {calls_made}")
        expect("Makefile [ssh]",
               not any(line.startswith("rsync") for line in calls_made),
               f"make ssh must not copy or restart anything, got {calls_made}")

        # `make console` is the only way to type Paper commands: it must land in
        # the screen session the unit starts the server in, and deploy nothing.
        result, output, calls_made = run(["make", "console"])
        expect("Makefile [console]",
               result.returncode == 0,
               f"make console must exit 0 against a healthy host, got {result.returncode}: {output[:200]!r}")
        expect("Makefile [console]",
               any(line.startswith("ssh") and "screen -r mc" in line
                   for line in calls_made),
               f"make console must attach to the unit's screen session, got {calls_made}")
        expect("Makefile [console]",
               not any(line.startswith("rsync") for line in calls_made),
               f"make console must not copy or restart anything, got {calls_made}")


@group("deploy-guards")
def check_deploy_guards():
    """Verify deploy refuses to run without a reachable host."""
    deploy_script = Path("scripts/deploy.sh")
    expect("scripts/deploy.sh", deploy_script.exists(), "scripts/deploy.sh must exist")
    if not deploy_script.exists():
        return

    # Missing DEPLOY_HOST.
    env_missing = {k: v for k, v in os.environ.items() if k != "DEPLOY_HOST"}
    result = subprocess.run(
        ["bash", str(deploy_script)],
        capture_output=True,
        text=True,
        env=env_missing,
        timeout=60,
    )
    output = result.stdout + result.stderr
    expect("scripts/deploy.sh [missing-host]",
           result.returncode != 0,
           f"missing DEPLOY_HOST must exit nonzero, got {result.returncode}: {output[:300]!r}")
    expect("scripts/deploy.sh [missing-host]",
           "DEPLOY_HOST" in output,
           "missing DEPLOY_HOST must name the unset input in its message")
    expect("scripts/deploy.sh [missing-host]",
           "rsync" not in output and "systemctl restart" not in output,
           "missing DEPLOY_HOST must not print rsync or restart commands")

    # Unreachable DEPLOY_HOST.
    env_unreachable = {**os.environ, "DEPLOY_HOST": "192.0.2.1"}
    result = subprocess.run(
        ["bash", str(deploy_script)],
        capture_output=True,
        text=True,
        env=env_unreachable,
        timeout=60,
    )
    output = result.stdout + result.stderr
    expect("scripts/deploy.sh [unreachable-host]",
           result.returncode != 0,
           f"unreachable DEPLOY_HOST must exit nonzero, got {result.returncode}: {output[:300]!r}")
    expect("scripts/deploy.sh [unreachable-host]",
           "192.0.2.1" in output,
           "unreachable DEPLOY_HOST must name the host that did not answer")
    expect("scripts/deploy.sh [unreachable-host]",
           "rsync" not in output and "systemctl restart" not in output,
           "unreachable DEPLOY_HOST must not print rsync or restart commands")


FAKE_TOFU = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_TOFU_COUNT"
n=$(wc -l < "$FAKE_TOFU_COUNT")
if [ "${FAKE_TOFU_MODE:-capacity}" = "auth" ]; then
    echo "Error: 401-Unauthorized, The required information to complete authentication was not provided" >&2
    exit 1
fi
if [ "${FAKE_TOFU_FAIL_CAPACITY:-0}" = "forever" ] || [ "$n" -le "${FAKE_TOFU_FAIL_CAPACITY:-0}" ]; then
    echo "Error: 500-InternalError, Out of host capacity." >&2
    exit 1
fi
echo "Apply complete! Resources: 1 added, 0 changed, 0 destroyed."
"""


def _run_retry(tmp, *, fail_capacity="0", mode="capacity", primary="3", maximum="6",
               delay="0", budget="3600"):
    """Run scripts/apply-retry.sh against a fake tofu and return (result, calls).

    Contract the script must implement (the checks below rely on it):
      TOFU_BIN                 tofu executable to run (the checks pass a fake)
      RETRY_SLEEP              seconds between attempts (checks pass 0)
      RETRY_BUDGET_SECONDS     total wall-clock budget for the loop
      RETRY_ATTEMPTS_PRIMARY   attempts at 2 OCPU / 12 GB before the fallback
      RETRY_MAX_ATTEMPTS       hard cap on total attempts
      one line per attempt:    "attempt 1/4: VM.Standard.A1.Flex 2 OCPU / 12 GB in availability domain index 0"
      one line on success:     "success: VM.Standard.A1.Flex 2 OCPU / 12 GB in availability domain index 1"
    """
    work = Path(tmp)
    fake = work / "fake-tofu"
    fake.write_text(FAKE_TOFU)
    fake.chmod(0o755)
    calls = work / "calls.log"
    calls.write_text("")
    env = {
        **os.environ,
        "TOFU_BIN": str(fake),
        "FAKE_TOFU_COUNT": str(calls),
        "FAKE_TOFU_FAIL_CAPACITY": fail_capacity,
        "FAKE_TOFU_MODE": mode,
        "RETRY_SLEEP": delay,
        "RETRY_BUDGET_SECONDS": budget,
        "RETRY_ATTEMPTS_PRIMARY": primary,
        "RETRY_MAX_ATTEMPTS": maximum,
    }
    result = subprocess.run(
        ["bash", "scripts/apply-retry.sh"], capture_output=True, text=True,
        env=env, timeout=120,
    )
    return result, [line for line in calls.read_text().splitlines() if line]


ATTEMPT_LINE = re.compile(
    r"attempt\s+(\d+)/(\d+):\s+VM\.Standard\.A1\.Flex\s+(\d+)\s+OCPU\s*/\s*(\d+)\s+GB",
    re.IGNORECASE,
)
SUCCESS_LINE = re.compile(
    r"success:.*VM\.Standard\.A1\.Flex\s+(\d+)\s+OCPU\s*/\s*(\d+)\s+GB",
    re.IGNORECASE,
)


@group("retry")
def check_retry():
    """Drive scripts/apply-retry.sh with a fake tofu executable."""
    script = Path("scripts/apply-retry.sh")
    expect("scripts/apply-retry.sh", script.exists(), "scripts/apply-retry.sh must exist")
    if not script.exists():
        return

    # Fake-tofu successes below make the script pin its winning AD in
    # infra/terraform.tfvars; the suite must never pin (or clobber) the
    # operator's real file, so save it now and restore it at the end.
    tfvars = Path("infra/terraform.tfvars")
    saved_tfvars = tfvars.read_text() if tfvars.exists() else None
    tfvars.unlink(missing_ok=True)

    # Two out-of-capacity errors then success: exactly three requests, all at
    # full size, and the operator is told which shape won.
    with tempfile.TemporaryDirectory() as tmp:
        result, calls = _run_retry(tmp, fail_capacity="2", primary="3", maximum="6")
        output = result.stdout + result.stderr
        apply_calls = calls
        expect("scripts/apply-retry.sh [transient]",
               result.returncode == 0,
               f"must succeed after transient capacity errors, got {result.returncode}: {output[-300:]!r}")
        expect("scripts/apply-retry.sh [transient]",
               not any("-target" in c for c in calls),
               f"the wrapper must not run targeted applies: nothing needs arming, got {calls}")
        expect("scripts/apply-retry.sh [transient]",
               len(apply_calls) == 3,
               f"two capacity errors then success must run tofu exactly 3 times, ran {len(apply_calls)}")
        attempts = ATTEMPT_LINE.findall(output)
        expect("scripts/apply-retry.sh [transient]",
               len(attempts) == 3,
               f"must print one attempt line per tofu run, got {attempts}")
        expect("scripts/apply-retry.sh [transient]",
               all(int(o) == 2 and int(m) == 12 for _, _, o, m in attempts),
               f"transient capacity errors must not downgrade the shape, got {attempts}")
        expect("scripts/apply-retry.sh [transient]",
               SUCCESS_LINE.search(output) is not None,
               f"must report the shape that succeeded, got {output[-300:]!r}")
        # Only variables declared in infra/variables.tf may be overridden; the
        # shape is a literal in infra/main.tf and tofu rejects -var for it.
        for call in apply_calls:
            overrides = set(re.findall(r"-var[ =](\w+)=", call))
            expect("scripts/apply-retry.sh [args]",
                   overrides <= {"ocpus", "memory_in_gbs", "availability_domain_index"},
                   f"must only override declared variables, got {sorted(overrides - {'ocpus', 'memory_in_gbs', 'availability_domain_index'})} in {call!r}")
            expect("scripts/apply-retry.sh [args]",
                   {"ocpus", "memory_in_gbs", "availability_domain_index"} <= overrides,
                   f"must request ocpus, memory_in_gbs and availability_domain_index explicitly, got {call!r}")

    # Capacity is per availability domain: the loop rotates AD indices across
    # attempts and pins the winner in infra/terraform.tfvars (git-ignored) so
    # later plain applies stay on the same AD instead of replacing the box.
    # Earlier successful runs above may have left a pin; clear it so the
    # rotation is actually exercised.
    tfvars.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        result, calls = _run_retry(tmp, fail_capacity="1", primary="3", maximum="6")
        output = result.stdout + result.stderr
        indexes = [
            m.group(1) for c in calls
            if (m := re.search(r"-var[ =]availability_domain_index[= ](\d+)", c))
        ]
        expect("scripts/apply-retry.sh [ad-rotation]",
               result.returncode == 0,
               f"must succeed once an AD has capacity, got {result.returncode}: {output[-300:]!r}")
        expect("scripts/apply-retry.sh [ad-rotation]",
               indexes == ["0", "1"],
               f"capacity errors must rotate AD index 0 then 1, got {indexes}")
        expect("scripts/apply-retry.sh [ad-rotation]",
               tfvars.exists()
               and re.search(r"^availability_domain_index = 1$", tfvars.read_text(), re.MULTILINE) is not None,
               "must pin the winning AD in infra/terraform.tfvars")

    # With a pin in place the loop must honor it: no rotation, no rewrite.
    tfvars.write_text("availability_domain_index = 2\n")
    with tempfile.TemporaryDirectory() as tmp:
        result, calls = _run_retry(tmp, fail_capacity="0")
        output = result.stdout + result.stderr
        indexes = [
            m.group(1) for c in calls
            if (m := re.search(r"-var[ =]availability_domain_index[= ](\d+)", c))
        ]
        expect("scripts/apply-retry.sh [ad-pin]",
               result.returncode == 0 and indexes == ["2"],
               f"a pinned AD must be honored instead of rotating, got {indexes}")
        expect("scripts/apply-retry.sh [ad-pin]",
               tfvars.read_text() == "availability_domain_index = 2\n",
               "a pinned AD file must not be rewritten")

    # Permanent capacity failure: after the primary attempts, fall back to the
    # smallest still-sufficient shape and keep trying, then report it winning.
    with tempfile.TemporaryDirectory() as tmp:
        result, calls = _run_retry(tmp, fail_capacity="3", primary="2", maximum="5")
        output = result.stdout + result.stderr
        attempts = ATTEMPT_LINE.findall(output)
        expect("scripts/apply-retry.sh [fallback]",
               result.returncode == 0,
               f"must succeed once the fallback shape gets capacity, got {result.returncode}: {output[-300:]!r}")
        expect("scripts/apply-retry.sh [fallback]",
               [(int(o), int(m)) for _, _, o, m in attempts] == [(2, 12), (2, 12), (1, 6), (1, 6)],
               f"must request 2/12 twice then fall back to 1/6, got {attempts}")
        apply_calls = calls
        expect("scripts/apply-retry.sh [fallback]",
               len(apply_calls) == 4 and all(
                   re.search(r"ocpus[= ]1\b", c) and re.search(r"memory_in_gbs[= ]6\b", c)
                   for c in apply_calls[2:]
               ),
               f"the last two tofu runs must request the 1 OCPU / 6 GB shape, got {apply_calls[2:]}")
        success = SUCCESS_LINE.search(output)
        expect("scripts/apply-retry.sh [fallback]",
               success is not None and (int(success.group(1)), int(success.group(2))) == (1, 6),
               f"must report the fallback shape as the winner, got {output[-300:]!r}")

    # Permanent capacity on both shapes: stop at the attempt cap, loudly.
    with tempfile.TemporaryDirectory() as tmp:
        result, calls = _run_retry(tmp, fail_capacity="forever", primary="2", maximum="4")
        output = result.stdout + result.stderr
        expect("scripts/apply-retry.sh [exhausted]",
               result.returncode != 0,
               "must exit nonzero when no attempt gets capacity")
        apply_calls = calls
        expect("scripts/apply-retry.sh [exhausted]",
               len(apply_calls) == 4,
               f"must stop at RETRY_MAX_ATTEMPTS=4, ran {len(apply_calls)} times")
        expect("scripts/apply-retry.sh [exhausted]",
               "Out of host capacity" in output,
               f"must surface tofu's capacity message, got {output[-300:]!r}")

    # Permanent capacity again, but the total time budget runs out first: the
    # loop must stop on the deadline, not only on the attempt cap.
    with tempfile.TemporaryDirectory() as tmp:
        result, calls = _run_retry(tmp, fail_capacity="forever", primary="2",
                                   maximum="6", delay="1", budget="1")
        expect("scripts/apply-retry.sh [budget]",
               result.returncode != 0,
               "must exit nonzero when the retry budget runs out")
        expect("scripts/apply-retry.sh [budget]",
               len(calls) < 6,
               f"the 1s budget must stop the loop before RETRY_MAX_ATTEMPTS=6, ran {len(calls)} times")

    # Any other error stops at once: retrying an auth failure hides it for hours.
    with tempfile.TemporaryDirectory() as tmp:
        result, calls = _run_retry(tmp, mode="auth")
        output = result.stdout + result.stderr
        expect("scripts/apply-retry.sh [auth]",
               result.returncode != 0,
               "a non-capacity error must exit nonzero")
        expect("scripts/apply-retry.sh [auth]",
               len(calls) == 1,
               f"a non-capacity error must not be retried, ran tofu {len(calls)} times")
        expect("scripts/apply-retry.sh [auth]",
               "401-Unauthorized" in output,
               f"must surface tofu's own error message, got {output[-300:]!r}")

    # End of group: put the operator's pin file back the way it was.
    if saved_tfvars is None:
        tfvars.unlink(missing_ok=True)
    else:
        tfvars.write_text(saved_tfvars)


@group("retry-limits")
def check_retry_limits():
    """Verify every attempt stays inside the Always Free ceiling and on ARM."""
    script = Path("scripts/apply-retry.sh")
    expect("scripts/apply-retry.sh", script.exists(), "scripts/apply-retry.sh must exist")
    if not script.exists():
        return

    with tempfile.TemporaryDirectory() as tmp:
        result, calls = _run_retry(tmp, fail_capacity="forever", primary="3", maximum="6")
        output = result.stdout + result.stderr
        attempts = ATTEMPT_LINE.findall(output)
        expect("scripts/apply-retry.sh [limits]",
               len(attempts) == 6,
               f"must print every attempt, got {len(attempts)}")
        for index, _, ocpus, memory in attempts:
            expect("scripts/apply-retry.sh [limits]",
                   int(ocpus) <= 2,
                   f"attempt {index} requests {ocpus} OCPU, above the Free ceiling of 2")
            expect("scripts/apply-retry.sh [limits]",
                   int(memory) <= 12,
                   f"attempt {index} requests {memory} GB, above the Free ceiling of 12")
        for call in calls:
            expect("scripts/apply-retry.sh [limits]",
                   re.search(r"ocpus[= ]2\b", call) is not None
                   or re.search(r"ocpus[= ]1\b", call) is not None,
                   f"every tofu run must request 1 or 2 OCPU, got {call!r}")
            for forbidden in ("VM.Standard.E", "VM.Standard.B", "x86", "amd64"):
                expect("scripts/apply-retry.sh [limits]",
                       forbidden not in call,
                       f"must never request an x86 shape, got {call!r}")


def runbook_section(text, heading):
    """Return *text* from *heading* up to the next top-level heading."""
    start = text.find(heading)
    if start < 0:
        return ""
    rest = text[start + len(heading):]
    end = rest.find("\n# ")
    return rest if end < 0 else rest[:end]


# The retired micro's name is assembled at runtime so this group can scan the
# repository — and this very file — for every trace of it without containing
# the literal string itself.
HUNT = "hu" + "nt"
RETIRED = HUNT + "er"


@group("no-" + RETIRED)
def check_retired_gone():
    """Verify the removed capacity sniper left nothing behind.

    The tenancy moved to Pay-As-You-Go, where launch priority makes the
    capacity lottery obsolete, so the x86 micro that used to snipe the ARM
    slot around the clock was removed from the repository entirely.
    """
    gone_files = [
        f"infra/{RETIRED}.tf",
        f"infra/{HUNT}.sh",
        f"infra/{RETIRED}-user-data.yaml.tpl",
    ]
    for rel in gone_files:
        expect(rel, not Path(rel).exists(),
               f"{rel} must not exist: the {RETIRED} was removed from the repository")

    # No resource, data source, dynamic group, policy or count may survive in
    # the rest of the module.
    for rel in ("infra/main.tf", "infra/variables.tf", "infra/outputs.tf"):
        path = Path(rel)
        if path.exists():
            expect(rel, RETIRED not in path.read_text().lower(),
                   f"{rel} must not mention the removed {RETIRED} resources")

    # The apply wrapper must enter the ARM capacity retry loop directly: no
    # arming stage, no targeted apply.
    retry = Path("scripts/apply-retry.sh")
    if retry.exists():
        text = retry.read_text()
        expect("scripts/apply-retry.sh", RETIRED not in text.lower(),
               "the arming loop must be gone: make apply retries capacity directly")
        expect("scripts/apply-retry.sh", "-target" not in text,
               "no targeted apply may remain: there is nothing left to arm")

    # The assertion suite itself must have dropped the group, the fake-tofu
    # arming branch, the arm-retry test and the script checks for it.
    suite = Path("scripts/tests/check.py")
    if suite.exists():
        expect("scripts/tests/check.py", RETIRED not in suite.read_text().lower(),
               "the assertion suite must not keep groups, fixtures or pins for the removed micro")

    # The docs must tell the plain capacity-retry story again: no paragraphs,
    # no adoption section, no decision row.
    for rel in ("docs/RUNBOOK.md", "README.md"):
        path = Path(rel)
        if path.exists():
            expect(rel, RETIRED not in path.read_text().lower(),
                   f"{rel} must not mention the removed micro")


@group("payg")
def check_payg():
    """Pin the PAYG upgrade runbook section and the README's honest cost row.

    The tenancy runs Pay-As-You-Go and OCI has no hard spending cap, so the
    only things standing between the operator and a surprise bill are written
    words: the upgrade step, the $1 budget tripwire, the allowance arithmetic,
    and the warning that an unattached reserved IP bills by itself. This
    group pins all of them so the numbers cannot silently rot.
    """
    runbook = Path("docs/RUNBOOK.md")
    readme = Path("README.md")
    expect("docs/RUNBOOK.md", runbook.exists(), "docs/RUNBOOK.md must exist")
    expect("README.md", readme.exists(), "README.md must exist")
    if not runbook.exists():
        return

    text = runbook.read_text()

    # The PAYG upgrade is a prerequisite step: after the one-time logins,
    # before the first apply.
    heading = "## The PAYG upgrade"
    start = text.find(heading)
    expect("docs/RUNBOOK.md", start >= 0, f"must contain heading {heading!r}")
    login_at = text.find("## Log in to OCI")
    apply_at = text.find("\n# First apply")
    expect("docs/RUNBOOK.md",
           0 <= login_at < start and 0 <= start < apply_at,
           "The PAYG upgrade must sit between the one-time logins and the first apply")
    if start < 0:
        return
    rest = text[start:]
    end = re.search(r"\n## |\n# ", rest)
    section = rest[: end.start()] if end else rest

    # The upgrade is a prerequisite: the login steps must not offer an apply
    # before it, or a reader following the steps in order skips it.
    login_section = text[login_at:start] if login_at >= 0 else ""
    expect("docs/RUNBOOK.md [payg]",
           "make plan" in login_section and "make apply" not in login_section,
           "the login steps must send the operator to make plan, not make apply: the PAYG upgrade comes first")

    # (1) The console upgrade to Pay-As-You-Go.
    expect("docs/RUNBOOK.md [payg]", "Pay-As-You-Go" in section,
           "must document upgrading the tenancy to Pay-As-You-Go")
    expect("docs/RUNBOOK.md [payg]",
           "Billing & Cost Management" in section and "Upgrade to Pay-As-You-Go" in section,
           "must name the console path and the upgrade action, not just the concept")
    expect("docs/RUNBOOK.md [payg]",
           "Always Free" in section and re.search(r"surviv", section, re.I) is not None,
           "must state that the Always Free allowance survives the upgrade")
    expect("docs/RUNBOOK.md [payg]", re.search(r"reversib", section, re.I) is not None,
           "must tell the operator to read the console's reversibility fine print before clicking")

    # (2) The $1 budget on the root compartment: the only tripwire.
    expect("docs/RUNBOOK.md [payg]", "$1" in section,
           "must create a $1 per-month budget")
    expect("docs/RUNBOOK.md [payg]", re.search(r"monthly", section, re.I) is not None,
           "the $1 budget must be set to a monthly processing period")
    expect("docs/RUNBOOK.md [payg]", re.search(r"root compartment", section, re.I) is not None,
           "the budget must be created on the root compartment")
    expect("docs/RUNBOOK.md [payg]", "50% actual" in section,
           "the budget must have a 50% actual alert rule")
    expect("docs/RUNBOOK.md [payg]", "100% actual" in section,
           "the budget must have a 100% actual alert rule")
    expect("docs/RUNBOOK.md [payg]", "100% forecast" in section,
           "the budget must have a 100% forecast alert rule")
    expect("docs/RUNBOOK.md [payg]",
           re.search(r"email address as the recipient", section, re.I) is not None,
           "the alert rules must name the operator's email address as their recipient")
    expect("docs/RUNBOOK.md [payg]",
           len(re.findall(r"\d+% (?:actual|forecast)\b", section)) >= 3,
           "must list all three alert rules, not just label them: 50% actual, 100% actual and 100% forecast")
    expect("docs/RUNBOOK.md [payg]", re.search(r"no hard spending cap", section, re.I) is not None,
           "must state plainly that OCI has no hard spending cap: budget alerts are email only")

    # (3) Withdraw the obsolete out-of-capacity support request.
    expect("docs/RUNBOOK.md [payg]",
           re.search(r"support request", section, re.I) is not None
           and re.search(r"withdraw", section, re.I) is not None,
           "must tell the operator to withdraw the out-of-capacity support request")
    expect("docs/RUNBOOK.md [payg]", re.search(r"out-of-capacity", section, re.I) is not None,
           "the withdrawal instruction must identify the case as the out-of-capacity one")

    # The allowance arithmetic that keeps this exact box at $0/month.
    for needle, message in (
        ("1,460", "must state the 2 OCPU continuous usage: 1,460 OCPU-hours"),
        ("1,500", "must name the 1,500 free OCPU-hours ceiling (2 OCPU continuously)"),
        ("8,760", "must state the 12 GB continuous usage: 8,760 GB-hours"),
        ("9,000", "must name the 9,000 free GB-hours ceiling (12 GB continuously)"),
        ("OCPU-hour", "must name the OCPU-hours unit"),
        ("GB-hour", "must name the GB-hours unit"),
        ("100 GB", "must name the 100 GB boot volume"),
        ("200 GB", "must name the 200 GB free block-storage allowance"),
        ("$0", "must state the box stays at $0/month"),
    ):
        expect("docs/RUNBOOK.md [payg]", needle in section, message)

    # The one silent billing risk: an unattached reserved public IP.
    expect("docs/RUNBOOK.md [payg]", re.search(r"unattached", section, re.I) is not None,
           "must warn that an unattached reserved public IP bills by itself")
    expect("docs/RUNBOOK.md [payg]",
           re.search(r"unattached reserved public IP bills", section, re.I) is not None,
           "the warning must say in one breath that an unattached reserved public IP bills")
    expect("docs/RUNBOOK.md [payg]", re.search(r"reserved public IP", section, re.I) is not None,
           "the warning must name the reserved public IP")
    expect("docs/RUNBOOK.md [payg]", re.search(r"destroy", section, re.I) is not None,
           "must say a destroyed box must take its reserved IP with it")

    if not readme.exists():
        return
    readme_text = readme.read_text()

    # The cost decision row is anchored to the PAYG reality.
    cost_row = next(
        (line for line in readme_text.splitlines()
         if line.strip().startswith("| Monthly cost")),
        "",
    )
    expect("README.md [cost row]", cost_row != "",
           "README.md must keep a Monthly cost decision row")
    for needle in ("$0/month", "Pay-As-You-Go tenancy inside Always Free allowances",
                   "$1 budget alert as the tripwire"):
        expect("README.md [cost row]", needle in cost_row,
               f"the Monthly cost row must state {needle!r}")

    # The retired capacity sniper's decision row stays gone.
    expect("README.md", RETIRED not in readme_text.lower(),
           f"README.md must not carry a capacity {RETIRED} row")


@group("docs")
def check_docs():
    """Verify the operator runbook exists and covers the full contract."""
    runbook = Path("docs/RUNBOOK.md")
    expect("docs/RUNBOOK.md", runbook.exists(), "docs/RUNBOOK.md must exist")
    if not runbook.exists():
        return

    text = runbook.read_text()
    # Identity before deploy: `make deploy` needs the tailnet name the identity
    # step discovers, so documenting the deploy first documents a failing step.
    required_headings = [
        "# Prerequisites",
        "# First apply",
        "# Public identity",
        "# Deploy",
        "# Overnight Chunky pregeneration",
        "# Whitelist",
        "# Day-two operations",
        "# Accepted risks",
    ]
    positions = []
    for heading in required_headings:
        idx = text.find(heading)
        expect(f"docs/RUNBOOK.md [{heading}]", idx >= 0,
               f"must contain heading {heading!r}")
        positions.append(idx)
    expect("docs/RUNBOOK.md",
           positions == sorted(positions) and all(p >= 0 for p in positions),
           "required headings must appear in order")

    checks = [
        ("OCI console", "must name the OCI console for the compartment OCID"),
        ("make login", "must name the make login target"),
        ("mc-session", "must name the session profile the login prompt asks for"),
        ("oci session authenticate", "must name the command that mints the short-lived token"),
        ("TF_VAR_tenancy_ocid", "must name the tenancy input"),
        ("TF_VAR_compartment_ocid", "must name the compartment input"),
        ("TF_VAR_tailscale_authkey", "must name the Tailscale key input"),
        ("cp .env.example .env", "must show how the git-ignored .env is created"),
        ("Tailscale admin console", "must name the Tailscale admin console"),
        ("Generate auth key", "must name the auth-key screen"),
        ("Access controls", "must name the screen that allows Tailscale SSH"),
        ("tailnet", "must mention joining the tailnet"),
        ("make apply", "must name the make apply command"),
        ("Out of host capacity", "must quote the capacity-retry message"),
        ("tofu -chdir=infra output", "must name the tofu output command"),
        ("public_ip", "must cite the public_ip output"),
        ("make deploy", "must name the make deploy command"),
        ("no manual bootstrap command", "must make plugin installs part of normal deploy"),
        ("make console", "must name the command that opens the server console"),
        ("Chunky", "must mention Chunky pregeneration"),
        ("chunky progress", "must check progress with chunky progress"),
        ("whitelist add", "must name the command that adds a player"),
        ("four", "must mention the four players"),
        ("journalctl", "must name journalctl for logs"),
        ("systemctl status paper.service", "must name how to check status"),
        ("systemctl start paper.service", "must name systemctl start"),
        ("systemctl stop paper.service", "must name systemctl stop"),
        ("systemctl restart paper.service", "must name systemctl restart"),
        ("no automated backups", "must state there are no automated backups"),
    ]
    for needle, message in checks:
        expect("docs/RUNBOOK.md", needle in text, message)

    # Pregeneration is checked with progress, never with the command that
    # deletes the task: `chunky cancel` would throw away an unfinished job.
    pregen = runbook_section(text, "# Overnight Chunky pregeneration")
    progress_at = pregen.find("chunky progress")
    cancel_at = pregen.find("chunky cancel")
    expect("docs/RUNBOOK.md [pregeneration]",
           progress_at >= 0,
           "must check pregeneration with chunky progress")
    expect("docs/RUNBOOK.md [pregeneration]",
           cancel_at < 0 or (progress_at < cancel_at and "deletes" in pregen[cancel_at:]),
           "must not use chunky cancel as a completion check: it deletes the task")

    # The backup must stop the service, copy the world by absolute path, and
    # start it again: a live copy is a torn snapshot, and `world` is not a path.
    backup = runbook_section(text, "## No automated backups")
    stop_at = backup.find("systemctl stop paper.service")
    copy_at = backup.find("/opt/minecraft/paper/hearth")
    start_at = backup.find("systemctl start paper.service")
    expect("docs/RUNBOOK.md [backup]",
           0 <= stop_at < copy_at,
           "must stop paper.service before copying /opt/minecraft/paper/hearth")
    expect("docs/RUNBOOK.md [backup]",
           copy_at >= 0 and start_at > copy_at,
           "must start paper.service again after copying the world")
    properties = Path("server/server.properties")
    level_name = ""
    if properties.exists():
        match = re.search(r"^level-name=(\S+)", properties.read_text(), re.M)
        level_name = match.group(1) if match else ""
    expect("docs/RUNBOOK.md [backup]",
           bool(level_name) and f"/opt/minecraft/paper/{level_name}" in backup,
           f"must copy the world the server actually uses (level-name={level_name!r})")

    # The console the runbook tells the operator to open must be the one the
    # unit actually starts the server in.
    unit = Path("server/paper.service")
    deploy_script = Path("scripts/deploy.sh")
    if unit.exists() and deploy_script.exists():
        unit_text = unit.read_text()
        session = re.search(r"-DmS\s+(\w+)", unit_text)
        expect("server/paper.service",
               session is not None,
               "ExecStart must run the server inside a named screen session")
        if session:
            expect("scripts/deploy.sh",
                   f"screen -r {session.group(1)}" in deploy_script.read_text(),
                   f"make console must attach to the {session.group(1)} screen session the unit starts")


@group("lucktab")
def check_lucktab():
    """Pin LuckTAB as the fifth reviewed plugin: tab list, chat, scoreboard.

    LuckTAB reads the LuckPerms groups the box already manages, so operator
    and friends get colored, sorted names without any further permission
    wiring. The decision is recorded in three places (plugins.json, the
    byte-identical cloud-init copy, the README row) and pinned here so the
    reviewed set cannot silently drift back to the core four.
    """
    plugins_path = Path("server/plugins.json")
    expect("server/plugins.json", plugins_path.exists(), "plugins.json must exist")
    if not plugins_path.exists():
        return

    try:
        doc = json.loads(plugins_path.read_text())
    except json.JSONDecodeError as exc:
        expect("server/plugins.json", False, f"must be valid JSON: {exc}")
        return

    plugins = doc.get("plugins", []) if isinstance(doc, dict) else []
    entry = next(
        (p for p in plugins if isinstance(p, dict) and p.get("name") == "LuckTAB"),
        None,
    )
    expect("server/plugins.json", entry is not None,
           "must pin LuckTAB: colored, sorted tab list, chat and scoreboard "
           "from the LuckPerms groups the box already manages")
    if entry is not None:
        expect("server/plugins.json [LuckTAB]",
               entry.get("version") == "3.0.0",
               f"LuckTAB must be pinned at 3.0.0, got {entry.get('version')!r}")
        sha256 = entry.get("sha256")
        expect("server/plugins.json [LuckTAB]",
               isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256 or "") is not None,
               f"LuckTAB needs the content-addressed sha256 of its exact jar, got {sha256!r}")
        expect("server/plugins.json [LuckTAB]",
               sha256 == "1575c4ef6e8ae18a10a51cd0e41f0b017e7f734504c1006b6ab93fd12b6a79f3",
               "LuckTAB must use the reviewed jar's pinned sha256")
        url = entry.get("url")
        expect("server/plugins.json [LuckTAB]",
               isinstance(url, str) and url.startswith("https://") and url.endswith(".jar"),
               f"LuckTAB must pin an https .jar URL, got {url!r}")

    # The exact reviewed set: cumulative — the core four plus LuckTAB plus
    # every plugin a later issue has reviewed in (Sleep, pinned by the
    # sleepvote group, is the sixth; DiscordSRV, pinned by the discord
    # group, is the seventh).
    names = {p.get("name") for p in plugins if isinstance(p, dict)}
    expect("server/plugins.json",
           names == {"CoreProtect", "LuckPerms", "EssentialsX", "Chunky", "LuckTAB", "Sleep", "DiscordSRV"},
           f"the reviewed plugin set must be the core four plus LuckTAB plus Sleep "
           f"plus DiscordSRV, got {sorted(n for n in names if n)}")

    # The bootstrap downloader must hash-check the same reviewed set on the
    # box: the cloud-init copy of plugins.json is byte-identical or nothing.
    cloud_init_path = Path("server/cloud-init.yaml")
    expect("server/cloud-init.yaml", cloud_init_path.exists(),
           "cloud-init document must exist")
    if cloud_init_path.exists():
        try:
            cloud_doc = yaml.safe_load(cloud_init_path.read_text())
        except yaml.YAMLError as exc:
            expect("server/cloud-init.yaml", False, f"must be valid YAML: {exc}")
            cloud_doc = None
        installed = {
            Path(str(e.get("path"))).name: e.get("content")
            for e in (cloud_doc.get("write_files", []) if isinstance(cloud_doc, dict) else [])
            if isinstance(e, dict)
        }
        expect("server/cloud-init.yaml",
               installed.get("plugins.json") == plugins_path.read_text(),
               "the plugins.json copy inside cloud-init must be byte-identical "
               "to server/plugins.json: the box must download the reviewed set")

    # The human-readable decision row names LuckTAB and its reason.
    readme_path = Path("README.md")
    expect("README.md", readme_path.exists(), "README.md must exist")
    if readme_path.exists():
        row = next(
            (line for line in readme_path.read_text().splitlines()
             if line.strip().startswith("| Plugins")),
            "",
        )
        expect("README.md [Plugins row]", "LuckTAB" in row,
               "the plugin-decision row must name LuckTAB")
        for needle in ("LuckPerms", "26.1.2"):
            expect("README.md [Plugins row]", needle in row,
                   f"the Plugins row must state LuckTAB's reason: LuckPerms-powered "
                   f"and actively maintained for Paper 26.1.2 (missing {needle!r})")

    # The tab-list config is tracked, not plugin-generated: deploy ships it, so
    # no placeholder branding above the players and no permanent sidebar HUD.
    config_path = Path("server/plugins/LuckTAB/config.yml")
    expect("server/plugins/LuckTAB/config.yml", config_path.exists(),
           "the tab-list config must be tracked so make deploy ships it")
    if config_path.exists():
        try:
            cfg = yaml.safe_load(config_path.read_text()) or {}
        except yaml.YAMLError as exc:
            cfg = {}
            expect("server/plugins/LuckTAB/config.yml", False,
                   f"must be valid YAML: {exc}")
        design = (((cfg.get("header-footer") or {}).get("designs") or {})
                  .get("default") or {})
        header = "\n".join(str(line) for line in design.get("header") or [])
        expect("server/plugins/LuckTAB/config.yml", "MyServer" not in header,
               f"the tab list header must carry no placeholder branding, got {header!r}")
        expect("server/plugins/LuckTAB/config.yml",
               (cfg.get("scoreboard") or {}).get("enabled") is False,
               "the sidebar must stay off: it is a permanent HUD on the right "
               "of every player's screen")


@group("sleepvote")
def check_sleepvote():
    """Pin Sleep as the sixth reviewed plugin: the night skips on a vote.

    With Sleep the night advances once the sleeping threshold is met, so
    nobody waits on the one AFK player in a bed; the threshold lives in
    the plugin's own generated config and defaults sanely. The decision is
    recorded in three places (plugins.json, the byte-identical cloud-init
    copy, the README row) and pinned here so the reviewed set cannot
    silently drift back to five.
    """
    plugins_path = Path("server/plugins.json")
    expect("server/plugins.json", plugins_path.exists(), "plugins.json must exist")
    if not plugins_path.exists():
        return

    try:
        doc = json.loads(plugins_path.read_text())
    except json.JSONDecodeError as exc:
        expect("server/plugins.json", False, f"must be valid JSON: {exc}")
        return

    plugins = doc.get("plugins", []) if isinstance(doc, dict) else []
    entry = next(
        (p for p in plugins if isinstance(p, dict) and p.get("name") == "Sleep"),
        None,
    )
    expect("server/plugins.json", entry is not None,
           "must pin Sleep: the night advances once the sleeping threshold is "
           "met, so nobody waits on the one AFK player in a bed")
    if entry is not None:
        expect("server/plugins.json [Sleep]",
               entry.get("version") == "v4.5.0",
               f"Sleep must be pinned at v4.5.0, got {entry.get('version')!r}")
        sha256 = entry.get("sha256")
        expect("server/plugins.json [Sleep]",
               isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256 or "") is not None,
               f"Sleep needs the content-addressed sha256 of its exact jar, got {sha256!r}")
        expect("server/plugins.json [Sleep]",
               sha256 == "85582b7989c61a581329fc3735263ea0fa71e04e0e3460cd273a1f41e0491bc4",
               "Sleep must use the reviewed jar's pinned sha256")
        url = entry.get("url")
        expect("server/plugins.json [Sleep]",
               isinstance(url, str) and url.startswith("https://") and url.endswith(".jar"),
               f"Sleep must pin an https .jar URL, got {url!r}")

    # The exact reviewed set: the core four plus LuckTAB plus Sleep plus
    # DiscordSRV (the seventh, pinned by the discord group), nothing else.
    names = {p.get("name") for p in plugins if isinstance(p, dict)}
    expect("server/plugins.json",
           names == {"CoreProtect", "LuckPerms", "EssentialsX", "Chunky", "LuckTAB", "Sleep", "DiscordSRV"},
           f"the reviewed plugin set must be the core four plus LuckTAB plus Sleep "
           f"plus DiscordSRV, got {sorted(n for n in names if n)}")

    # The bootstrap downloader must hash-check the same reviewed set on the
    # box: the cloud-init copy of plugins.json is byte-identical or nothing.
    cloud_init_path = Path("server/cloud-init.yaml")
    expect("server/cloud-init.yaml", cloud_init_path.exists(),
           "cloud-init document must exist")
    if cloud_init_path.exists():
        try:
            cloud_doc = yaml.safe_load(cloud_init_path.read_text())
        except yaml.YAMLError as exc:
            expect("server/cloud-init.yaml", False, f"must be valid YAML: {exc}")
            cloud_doc = None
        installed = {
            Path(str(e.get("path"))).name: e.get("content")
            for e in (cloud_doc.get("write_files", []) if isinstance(cloud_doc, dict) else [])
            if isinstance(e, dict)
        }
        expect("server/cloud-init.yaml",
               installed.get("plugins.json") == plugins_path.read_text(),
               "the plugins.json copy inside cloud-init must be byte-identical "
               "to server/plugins.json: the box must download the reviewed set")

    # The human-readable decision row names Sleep and its reason.
    readme_path = Path("README.md")
    expect("README.md", readme_path.exists(), "README.md must exist")
    if readme_path.exists():
        row = next(
            (line for line in readme_path.read_text().splitlines()
             if line.strip().startswith("| Plugins")),
            "",
        )
        expect("README.md [Plugins row]", "Sleep" in row,
               "the plugin-decision row must name Sleep")
        for needle in ("26.1.2", "sleeping threshold"):
            expect("README.md [Plugins row]", needle in row,
                   f"the Plugins row must state Sleep's reason: the maintained "
                   f"multi-player sleep plugin for Paper 26.1.2, with the night "
                   f"advancing once the sleeping threshold is met (missing {needle!r})")


@group("discord")
def check_discord():
    """Pin DiscordSRV as the seventh reviewed plugin: chat on phones.

    DiscordSRV bridges in-game chat to a channel of the friends' Discord
    server, so game chat is readable from a phone, and the group's voice
    lives in the linked Discord voice channel - which DiscordSRV does not
    carry into the game. The decision is recorded in three places
    (plugins.json, the byte-identical cloud-init copy, the README row) plus
    the runbook's operator walkthrough for the only external setup in the
    QoL set, and pinned here so the reviewed set cannot silently drift
    back to six.
    """
    plugins_path = Path("server/plugins.json")
    expect("server/plugins.json", plugins_path.exists(), "plugins.json must exist")
    if not plugins_path.exists():
        return

    try:
        doc = json.loads(plugins_path.read_text())
    except json.JSONDecodeError as exc:
        expect("server/plugins.json", False, f"must be valid JSON: {exc}")
        return

    plugins = doc.get("plugins", []) if isinstance(doc, dict) else []
    entry = next(
        (p for p in plugins if isinstance(p, dict) and p.get("name") == "DiscordSRV"),
        None,
    )
    expect("server/plugins.json", entry is not None,
           "must pin DiscordSRV: it bridges in-game chat to the friends' "
           "Discord server so game chat is reachable from phones")
    if entry is not None:
        expect("server/plugins.json [DiscordSRV]",
               entry.get("version") == "1.30.5",
               f"DiscordSRV must be pinned at 1.30.5, got {entry.get('version')!r}")
        sha256 = entry.get("sha256")
        expect("server/plugins.json [DiscordSRV]",
               isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256 or "") is not None,
               f"DiscordSRV needs the content-addressed sha256 of its exact jar, got {sha256!r}")
        expect("server/plugins.json [DiscordSRV]",
               sha256 == "ef2fa1f2eb146c7c77412b7190a7dd33f1fc91282683fe45407739554c8aefef",
               "DiscordSRV must use the reviewed jar's pinned sha256")
        url = entry.get("url")
        expect("server/plugins.json [DiscordSRV]",
               isinstance(url, str) and url.startswith("https://") and url.endswith(".jar"),
               f"DiscordSRV must pin an https .jar URL, got {url!r}")

    # The exact reviewed set: the core four plus LuckTAB plus Sleep plus
    # DiscordSRV, nothing else.
    names = {p.get("name") for p in plugins if isinstance(p, dict)}
    expect("server/plugins.json",
           names == {"CoreProtect", "LuckPerms", "EssentialsX", "Chunky", "LuckTAB", "Sleep", "DiscordSRV"},
           f"the reviewed plugin set must be the core four plus LuckTAB plus Sleep "
           f"plus DiscordSRV, got {sorted(n for n in names if n)}")

    # The bootstrap downloader must hash-check the same reviewed set on the
    # box: the cloud-init copy of plugins.json is byte-identical or nothing.
    cloud_init_path = Path("server/cloud-init.yaml")
    expect("server/cloud-init.yaml", cloud_init_path.exists(),
           "cloud-init document must exist")
    if cloud_init_path.exists():
        try:
            cloud_doc = yaml.safe_load(cloud_init_path.read_text())
        except yaml.YAMLError as exc:
            expect("server/cloud-init.yaml", False, f"must be valid YAML: {exc}")
            cloud_doc = None
        installed = {
            Path(str(e.get("path"))).name: e.get("content")
            for e in (cloud_doc.get("write_files", []) if isinstance(cloud_doc, dict) else [])
            if isinstance(e, dict)
        }
        expect("server/cloud-init.yaml",
               installed.get("plugins.json") == plugins_path.read_text(),
               "the plugins.json copy inside cloud-init must be byte-identical "
               "to server/plugins.json: the box must download the reviewed set")

    # The human-readable decision row names DiscordSRV and its reason.
    readme_path = Path("README.md")
    expect("README.md", readme_path.exists(), "README.md must exist")
    if readme_path.exists():
        row = next(
            (line for line in readme_path.read_text().splitlines()
             if line.strip().startswith("| Plugins")),
            "",
        )
        expect("README.md [Plugins row]", "DiscordSRV" in row,
               "the plugin-decision row must name DiscordSRV")
        for needle in ("bridges in-game chat", "26.1.2", "Fabric"):
            expect("README.md [Plugins row]", needle in row,
                   f"the Plugins row must state DiscordSRV's reason: it bridges "
                   f"in-game chat to the friends' Discord server, verified for "
                   f"Paper 26.1.2, with positional in-game voice deferred to the "
                   f"Fabric migration (missing {needle!r})")

    # The runbook walkthrough for the only external setup in the QoL set.
    runbook_path = Path("docs/RUNBOOK.md")
    expect("docs/RUNBOOK.md", runbook_path.exists(), "docs/RUNBOOK.md must exist")
    if runbook_path.exists():
        section = runbook_section(runbook_path.read_text(), "# Discord chat bridge")
        expect("docs/RUNBOOK.md [DiscordSRV]", section != "",
               "must contain a top-level '# Discord chat bridge' section")
        checks = [
            ("DiscordSRV", "must name the DiscordSRV plugin"),
            ("Discord Developer Portal", "must name the Discord Developer Portal"),
            ("New Application", "must walk through creating the Discord application"),
            ("Bot", "must walk through creating the bot"),
            ("Message Content Intent", "must tell the operator to enable the Message Content intent"),
            ("Server Members Intent", "must tell the operator to enable the Server Members intent"),
            ("Presence Intent", "must tell the operator to enable the Presence intent"),
            ("invite the bot", "must tell the operator to invite the bot to the friends' server"),
            ("View Channel", "must tell the operator to grant the View Channel permission"),
            ("Send Messages", "must tell the operator to grant the Send Messages permission"),
            ("Read Message History", "must tell the operator to grant the Read Message History permission"),
            ("config.yml", "must name the plugin's generated config on the box"),
            ('BotToken: "BOTTOKEN"', "must name the generated config's top-level BotToken field"),
            ('Channels: {"global":',
             "must put the chat channel ID in the generated config's default "
             "'global' channel entry"),
            ("token", "must tell the operator to paste the bot token on the box"),
            ("channel ID", "must tell the operator to paste the chat channel ID on the box"),
            ("Tailscale authkey", "must treat the bot token like the Tailscale authkey"),
            ("never in the repository", "must state the token never enters the repository"),
            ("voice is friends joining a Discord call", "must state the voice boundary honestly"),
            ("positional in-game voice", "must defer positional in-game voice explicitly"),
            ("Fabric", "must name the Fabric migration as the home of positional voice"),
        ]
        for needle, message in checks:
            expect("docs/RUNBOOK.md [DiscordSRV]", needle in section, message)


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
        # Default run skips the infra group unless the module exists, so the
        # repository gate stays green before the module is created.
        def runnable(name):
            # A group whose subject does not exist yet is skipped in the default
            # run (an explicit group name still runs and fails), so the gate
            # stays green while a slice is still unimplemented.
            if name == "infra":
                return Path("infra").is_dir()
            if name in ("retry", "retry-limits"):
                return Path("scripts/apply-retry.sh").exists()
            if name == "docs":
                return Path("docs/RUNBOOK.md").exists()
            return True

        order = [name for name in GROUPS.keys() if runnable(name)]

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

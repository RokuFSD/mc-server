# The capacity hunter: an Always Free x86 micro that snipes the ARM slot 24/7.
# A1 slots open for minutes and are taken by other people's bots, so manual
# `make apply` sessions lose; the hunter never sleeps and never costs anything.
# It authenticates as itself (instance principal), so no permanent API key
# exists anywhere. When it captures the box, the operator imports it
# (docs/RUNBOOK.md, "When the hunter captures the box") and retires the hunter.

data "oci_core_images" "hunter_x86" {
  compartment_id   = var.tenancy_ocid
  operating_system = "Canonical Ubuntu"
  shape            = "VM.Standard.E2.1.Micro"

  # LTS releases only, same rule as the ARM image discovery.
  filter {
    name   = "operating_system_version"
    values = ["^(24|26)\\.04$"]
    regex  = true
  }

  sort_by    = "TIMECREATED"
  sort_order = "DESC"
}

resource "oci_core_instance" "hunter" {
  # The x86 free micro shape is rarely out of capacity, so this launch almost
  # never fails; a dead hunter is recreated by the next `make apply`.
  compartment_id = local.compartment_id
  # Same element() wrap as the mc instance: the arming retry loop rotates
  # this index, and ignore_changes keeps later full applies from ever moving
  # an armed hunter between domains.
  availability_domain = element(
    data.oci_identity_availability_domains.ads.availability_domains,
    var.availability_domain_index
  ).name
  display_name = "${var.instance_name}-hunter"
  shape        = "VM.Standard.E2.1.Micro"

  source_details {
    source_type = "image"
    source_id   = data.oci_core_images.hunter_x86.images[0].id
  }

  create_vnic_details {
    subnet_id        = local.subnet_id
    assign_public_ip = false
  }

  metadata = {
    user_data = base64encode(templatefile("${path.module}/hunter-user-data.yaml.tpl", {
      # The launch spec the hunter passes on to the real box: same subnet,
      # same ARM image, same first-boot cloud-init as oci_core_instance.mc.
      spec_b64 = base64encode(join("\n", [
        "COMPARTMENT_ID=${local.compartment_id}",
        "INSTANCE_NAME=${var.instance_name}",
        "SUBNET_ID=${local.subnet_id}",
        "IMAGE_ID=${local.image_ocid}",
        "USER_DATA_B64=${base64encode(file("${path.module}/../server/cloud-init.yaml"))}",
        "AD_NAMES=${join(",", [for ad in data.oci_identity_availability_domains.ads.availability_domains : ad.name])}",
        "TAILSCALE_AUTHKEY=${var.tailscale_authkey}",
      ]))
      hunt_b64 = base64encode(file("${path.module}/hunt.sh"))
    }))
  }

  lifecycle {
    precondition {
      condition     = length(data.oci_core_images.hunter_x86.images) > 0
      error_message = "No Ubuntu LTS x86 image was found in this region; set image_ocid or pick a manual launch window to arm the hunter."
    }

    # The AD is a launch-time choice only; an armed hunter must never be
    # planned for replacement because a later apply rotated the index.
    ignore_changes = [availability_domain]
  }
}

resource "oci_identity_dynamic_group" "hunter" {
  compartment_id = var.tenancy_ocid
  name           = "${var.instance_name}-hunter-dg"
  description    = "The capacity hunter instance; allowed to launch the mc-box."
  matching_rule  = "ALL {instance.id = ${oci_core_instance.hunter.id}}"
}

resource "oci_identity_policy" "hunter" {
  compartment_id = var.tenancy_ocid
  name           = "${var.instance_name}-hunter-policy"
  description    = "Let the hunter instance launch the ARM box in the same compartment."
  statements = [
    "Allow dynamic-group ${oci_identity_dynamic_group.hunter.name} to manage instance-family in compartment id ${local.compartment_id}",
    "Allow dynamic-group ${oci_identity_dynamic_group.hunter.name} to use virtual-network-family in compartment id ${local.compartment_id}",
  ]
}

provider "oci" {
  config_file_profile = var.config_file_profile
  region              = var.region
}

data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

data "oci_core_vcns" "default" {
  compartment_id = var.tenancy_ocid

  filter {
    name   = "is_default"
    values = [true]
  }
}

data "oci_core_subnets" "default" {
  compartment_id = var.tenancy_ocid
  vcn_id         = local.vcn_id

  filter {
    name   = "is_default"
    values = [true]
  }

  filter {
    name   = "prohibit_public_ip_on_vnic"
    values = [false]
  }
}

data "oci_core_images" "ubuntu_lts" {
  # Only queried when no explicit image is given, so an override cannot be
  # blocked by a region with no matching image or a discovery permission error.
  count = var.image_ocid == "" ? 1 : 0

  compartment_id   = var.tenancy_ocid
  operating_system = "Canonical Ubuntu"
  shape            = "VM.Standard.A1.Flex"

  # LTS releases only: an interim release such as 29.04 must never win this sort.
  filter {
    name   = "operating_system_version"
    values = ["^(24|26)\\.04$"]
    regex  = true
  }

  sort_by    = "TIMECREATED"
  sort_order = "DESC"
}

locals {
  vcn_id                   = data.oci_core_vcns.default.virtual_networks[0].id
  subnet_id                = data.oci_core_subnets.default.subnets[0].id
  default_security_list_id = data.oci_core_vcns.default.virtual_networks[0].default_security_list_id

  # Zero-length when the data source is disabled; try() keeps the reference safe.
  discovered_image_ids = flatten([for d in data.oci_core_images.ubuntu_lts : d.images[*].id])
  image_ocid           = var.image_ocid != "" ? var.image_ocid : try(local.discovered_image_ids[0], "")
}

resource "oci_core_default_security_list" "default" {
  manage_default_resource_id = local.default_security_list_id

  egress_security_rules {
    protocol    = "all"
    destination = "0.0.0.0/0"
  }
}

resource "oci_core_instance" "mc" {
  compartment_id      = var.compartment_ocid
  availability_domain = data.oci_identity_availability_domains.ads.availability_domains[0].name
  display_name        = var.instance_name
  shape               = "VM.Standard.A1.Flex"

  shape_config {
    ocpus         = var.ocpus
    memory_in_gbs = var.memory_in_gbs
  }

  source_details {
    source_type             = "image"
    source_id               = local.image_ocid
    boot_volume_size_in_gbs = var.boot_volume_size_in_gbs
  }

  create_vnic_details {
    subnet_id        = local.subnet_id
    assign_public_ip = false
  }

  metadata = {
    # The box joins the tailnet on first boot, so it is reachable as
    # ubuntu@<tailscale_hostname>.<tailnet>.ts.net without an SSH key or an
    # ingress rule. The key comes from the environment, never from the repo.
    tailscale_authkey  = var.tailscale_authkey
    tailscale_hostname = var.instance_name

    # OCI expects base64-encoded user_data; raw YAML is rejected or ignored.
    user_data = base64encode(file("${path.module}/../server/cloud-init.yaml"))
  }

  lifecycle {
    precondition {
      condition     = local.image_ocid != ""
      error_message = "No Ubuntu LTS image was found in this region; set image_ocid to a specific image."
    }
  }
}

data "oci_core_vnic_attachments" "mc" {
  compartment_id = var.compartment_ocid
  instance_id    = oci_core_instance.mc.id
}

data "oci_core_private_ips" "mc_primary" {
  vnic_id = data.oci_core_vnic_attachments.mc.vnic_attachments[0].vnic_id

  filter {
    name   = "is_primary"
    values = [true]
  }
}

resource "oci_core_public_ip" "mc" {
  compartment_id = var.tenancy_ocid
  lifetime       = "RESERVED"
  private_ip_id  = data.oci_core_private_ips.mc_primary.private_ips[0].id
}

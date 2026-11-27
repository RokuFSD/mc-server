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
  compartment_id   = var.tenancy_ocid
  operating_system = "Canonical Ubuntu"
  shape            = var.shape

  filter {
    name   = "display_name"
    values = ["^Canonical-Ubuntu-\\d+\\.04-.*-(?:aarch64|arm64)-.*"]
    regex  = true
  }

  sort_by    = "TIMECREATED"
  sort_order = "DESC"
}

locals {
  vcn_id                   = data.oci_core_vcns.default.virtual_networks[0].id
  subnet_id                = data.oci_core_subnets.default.subnets[0].id
  default_security_list_id = data.oci_core_vcns.default.virtual_networks[0].default_security_list_id
  image_ocid               = var.image_ocid != "" ? var.image_ocid : data.oci_core_images.ubuntu_lts.images[0].id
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
  shape               = var.shape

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
    user_data = file("${path.module}/../server/cloud-init.yaml")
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

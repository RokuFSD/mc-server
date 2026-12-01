provider "oci" {
  # SecurityToken: the profile from `make login` is a short-lived browser
  # session, so no permanent API signing key ever exists.
  auth                = "SecurityToken"
  config_file_profile = var.config_file_profile
  region              = var.region
}

locals {
  # Empty compartment_ocid means the tenancy's root compartment, so the box and
  # the network created for it always land in the same folder.
  compartment_id = var.compartment_ocid != "" ? var.compartment_ocid : var.tenancy_ocid
}

data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

# OCI has no AWS-style default VPC: a fresh tenancy contains zero VCNs, and VCNs
# carry no is_default flag, so there is nothing to discover. The network is
# created here and `tofu apply` rebuilds it from nothing like everything else.
resource "oci_core_vcn" "mc" {
  compartment_id = local.compartment_id
  cidr_blocks    = ["10.0.0.0/16"]
  display_name   = "${var.instance_name}-vcn"
}

# Egress-only internet: the box initiates everything (Paper downloads, package
# installs, WireGuard to the tailnet); ingress stays closed in the security list.
resource "oci_core_internet_gateway" "mc" {
  compartment_id = local.compartment_id
  vcn_id         = oci_core_vcn.mc.id
  display_name   = "${var.instance_name}-igw"
  enabled        = true
}

resource "oci_core_default_route_table" "mc" {
  manage_default_resource_id = oci_core_vcn.mc.default_route_table_id

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.mc.id
  }
}

resource "oci_core_subnet" "mc" {
  compartment_id = local.compartment_id
  vcn_id         = oci_core_vcn.mc.id
  cidr_block     = "10.0.1.0/24"
  display_name   = "${var.instance_name}-subnet"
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
  subnet_id = oci_core_subnet.mc.id

  # Zero-length when the data source is disabled; try() keeps the reference safe.
  discovered_image_ids = flatten([for d in data.oci_core_images.ubuntu_lts : d.images[*].id])
  image_ocid           = var.image_ocid != "" ? var.image_ocid : try(local.discovered_image_ids[0], "")
}

resource "oci_core_default_security_list" "default" {
  manage_default_resource_id = oci_core_vcn.mc.default_security_list_id

  egress_security_rules {
    protocol    = "all"
    destination = "0.0.0.0/0"
  }

  # shortcut: friends without Tailscale join through the public Minecraft port;
  # the in-game whitelist and online-mode are the guards, and ops still use the
  # tailnet for SSH. Remove this block to go back to tailnet-only.
  ingress_security_rules {
    protocol = "6" # TCP
    source   = "0.0.0.0/0"

    tcp_options {
      min = 25575
      max = 25575
    }
  }
}

resource "oci_core_instance" "mc" {
  compartment_id = local.compartment_id
  # element() wraps out-of-range indices instead of crashing the plan with
  # an Invalid index error, so an AD rotation over an empty domain degrades
  # to another AD rather than killing the whole loop.
  availability_domain = element(
    data.oci_identity_availability_domains.ads.availability_domains,
    var.availability_domain_index
  ).name
  display_name = var.instance_name
  shape        = "VM.Standard.A1.Flex"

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

    # The AD and the launch metadata (cloud-init user_data + the one-use
    # tailscale key) are launch-time choices. Once the box exists, no apply may
    # plan a replacement just because the repo's boot config moved on;
    # make destroy && make apply is the deliberate rebuild path.
    ignore_changes = [availability_domain, metadata]
  }
}

data "oci_core_vnic_attachments" "mc" {
  compartment_id = local.compartment_id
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

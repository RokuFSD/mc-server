variable "region" {
  description = "OCI region. The tenancy home region is permanent; sa-vinhedo-1 is the fallback if sa-saopaulo-1 is unavailable."
  type        = string
  default     = "sa-saopaulo-1"
}

variable "config_file_profile" {
  description = "Session profile in ~/.oci/config written by `make login` (oci session authenticate). Holds an ephemeral key and a token, not a permanent API key."
  type        = string
  default     = "mc-session"
}

variable "tenancy_ocid" {
  description = "OCID of the OCI tenancy."
  type        = string
}

variable "compartment_ocid" {
  description = "OCID of the compartment where the instance is created. Empty means the tenancy's root compartment — the same place the default VCN lookup uses — so the box and its network always share one folder. Set it only if you ever create a named compartment."
  type        = string
  default     = ""
}

variable "availability_domain_index" {
  description = "Zero-based index into the region's availability domains. Capacity is tracked per AD, so scripts/apply-retry.sh rotates this across attempts; after a successful launch it pins the winner in infra/terraform.tfvars."
  type        = number
  default     = 0
}

variable "image_ocid" {
  description = "OCID of the arm64 Ubuntu LTS image used to boot the instance. When empty, the module discovers the latest Canonical Ubuntu LTS aarch64 image in the region."
  type        = string
  default     = ""
}

variable "instance_name" {
  description = "Base name for the instance, its display name in the OCI console, and its tailnet hostname."
  type        = string
  default     = "mc-box"
}

variable "tailscale_authkey" {
  description = "Tailscale auth key the box uses to join the tailnet on first boot, supplied as TF_VAR_tailscale_authkey. Also enables Tailscale SSH, so no SSH key or ingress rule is needed."
  type        = string
  sensitive   = true
}

variable "ocpus" {
  description = "Number of OCPUs. Hard ceiling is 2: above it Oracle bills ~$7 per OCPU per month."
  type        = number
  default     = 2

  validation {
    condition     = var.ocpus <= 2
    error_message = "ocpus must not exceed the Always Free ceiling of 2."
  }
}

variable "memory_in_gbs" {
  description = "Memory in GB. Hard ceiling is 12; 4 players need a fraction of it."
  type        = number
  default     = 12

  validation {
    condition     = var.memory_in_gbs <= 12
    error_message = "memory_in_gbs must not exceed the Always Free ceiling of 12."
  }
}

variable "boot_volume_size_in_gbs" {
  description = "Boot volume size in GB. 100 leaves room for worlds inside the 200 GB Free allowance."
  type        = number
  default     = 100

  validation {
    condition     = var.boot_volume_size_in_gbs <= 200
    error_message = "boot_volume_size_in_gbs must not exceed the Always Free block-storage allowance of 200 GB: above it Oracle bills per GB."
  }
}

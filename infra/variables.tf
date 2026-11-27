variable "region" {
  description = "OCI region. The tenancy home region is permanent; sa-vinhedo-1 is the fallback if sa-saopaulo-1 is unavailable."
  type        = string
  default     = "sa-saopaulo-1"
}

variable "config_file_profile" {
  description = "Profile name in the operator's ~/.oci/config file."
  type        = string
  default     = "DEFAULT"
}

variable "tenancy_ocid" {
  description = "OCID of the OCI tenancy."
  type        = string
}

variable "compartment_ocid" {
  description = "OCID of the compartment where the instance is created."
  type        = string
}

variable "subnet_ocid" {
  description = "OCID of the subnet to attach the instance to."
  type        = string
}

variable "source_image_ocid" {
  description = "OCID of the OS image used to boot the instance."
  type        = string
}

variable "instance_name" {
  description = "Base name for the instance and its display name in the OCI console."
  type        = string
  default     = "mc-box"
}

variable "shape" {
  description = "OCI compute shape. VM.Standard.A1.Flex is the Always Free ARM shape."
  type        = string
  default     = "VM.Standard.A1.Flex"
}

variable "instance_ocpus" {
  description = "Number of OCPUs. Hard ceiling is 2: above it Oracle bills ~$7 per OCPU per month."
  type        = number
  default     = 2
}

variable "instance_memory_in_gbs" {
  description = "Memory in GB. Hard ceiling is 12; 4 players need a fraction of it."
  type        = number
  default     = 12
}

variable "boot_volume_size_in_gbs" {
  description = "Boot volume size in GB. 100 leaves room for worlds inside the 200 GB Free allowance."
  type        = number
  default     = 100
}

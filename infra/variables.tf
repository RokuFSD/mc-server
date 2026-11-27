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

variable "user_ocid" {
  description = "OCID of the OCI user that owns the API key in ~/.oci/config."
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
  description = "Number of OCPUs for the instance. Free tier allows up to 4."
  type        = number
  default     = 4
}

variable "instance_memory_in_gbs" {
  description = "Memory in GB for the instance. Free tier allows up to 24 GB with 4 OCPUs."
  type        = number
  default     = 24
}

variable "boot_volume_size_in_gbs" {
  description = "Boot volume size in GB. Free tier allows up to 200 GB."
  type        = number
  default     = 200
}

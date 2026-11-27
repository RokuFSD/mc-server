output "display_name" {
  description = "Display name of the OCI instance."
  value       = oci_core_instance.mc.display_name
}

output "id" {
  description = "OCID of the OCI instance."
  value       = oci_core_instance.mc.id
}

output "public_ip" {
  description = "Reserved public IP address of the instance."
  value       = oci_core_public_ip.mc.ip_address
}

output "public_ip_id" {
  description = "OCID of the reserved public IP."
  value       = oci_core_public_ip.mc.id
}

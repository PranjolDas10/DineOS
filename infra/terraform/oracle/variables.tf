variable "tenancy_ocid" {
  type        = string
  description = "Profile > Tenancy: the OCID."
}

variable "compartment_ocid" {
  type        = string
  description = "Compartment for every resource (the tenancy OCID uses the root compartment)."
}

variable "region" {
  type        = string
  description = "Your home region, e.g. us-ashburn-1. Always Free A1 capacity exists only there."
}

variable "ssh_public_key" {
  type        = string
  description = "Contents of your SSH public key (~/.ssh/id_ed25519.pub)."
}

variable "admin_cidr" {
  type        = string
  description = "Your public IP as a /32 (curl -4 ifconfig.me). The only address allowed to SSH."
  validation {
    condition     = can(cidrhost(var.admin_cidr, 0)) && var.admin_cidr != "0.0.0.0/0"
    error_message = "Use your own address, e.g. 203.0.113.7/32, never 0.0.0.0/0."
  }
}

variable "availability_domain_index" {
  type        = number
  default     = 0
  description = "Try 1 or 2 if Oracle reports 'Out of host capacity' for A1 in the first."
}

# The Always Free allowance is 4 OCPUs and 24 GB in total across all A1 VMs.
variable "ocpus" {
  type    = number
  default = 4
}

variable "memory_in_gbs" {
  type    = number
  default = 24
}

# Always Free includes 200 GB of block storage in total.
variable "boot_volume_gbs" {
  type    = number
  default = 100
}

variable "repo_url" {
  type    = string
  default = "https://github.com/PranjolDas10/DineOS.git"
}

variable "repo_ref" {
  type        = string
  default     = "main"
  description = "Branch or tag to check out (a release tag makes rollback a checkout)."
}

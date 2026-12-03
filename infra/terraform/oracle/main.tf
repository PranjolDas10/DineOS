# One Always Free Ampere A1 VM (4 OCPUs, 24 GB: the whole free allowance) in its own network.
# Opens 80/443 to everyone and SSH only to admin_cidr. cloud-init installs Docker, clones the
# repo and enables a systemd unit that starts the stack once infra/.env exists (secrets never
# pass through Terraform state or instance metadata). See docs/go-live.md.

terraform {
  required_version = ">= 1.6"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "~> 7.0"
    }
  }
}

provider "oci" {
  region = var.region
}

data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

data "oci_core_images" "ubuntu" {
  compartment_id           = var.compartment_ocid
  operating_system         = "Canonical Ubuntu"
  operating_system_version = "24.04"
  shape                    = local.shape
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

locals {
  shape = "VM.Standard.A1.Flex"
}

resource "oci_core_vcn" "dineos" {
  compartment_id = var.compartment_ocid
  cidr_blocks    = ["10.0.0.0/16"]
  display_name   = "dineos"
  dns_label      = "dineos"
}

resource "oci_core_internet_gateway" "dineos" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.dineos.id
  display_name   = "dineos"
}

resource "oci_core_route_table" "dineos" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.dineos.id
  display_name   = "dineos"
  route_rules {
    destination       = "0.0.0.0/0"
    network_entity_id = oci_core_internet_gateway.dineos.id
  }
}

resource "oci_core_security_list" "dineos" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.dineos.id
  display_name   = "dineos"

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
  }

  ingress_security_rules {
    description = "SSH from the admin's address only"
    source      = var.admin_cidr
    protocol    = "6"
    tcp_options {
      min = 22
      max = 22
    }
  }

  dynamic "ingress_security_rules" {
    for_each = [80, 443]
    content {
      description = "HTTP(S) to Caddy"
      source      = "0.0.0.0/0"
      protocol    = "6"
      tcp_options {
        min = ingress_security_rules.value
        max = ingress_security_rules.value
      }
    }
  }

  ingress_security_rules {
    description = "HTTP/3 to Caddy"
    source      = "0.0.0.0/0"
    protocol    = "17"
    udp_options {
      min = 443
      max = 443
    }
  }
}

resource "oci_core_subnet" "dineos" {
  compartment_id    = var.compartment_ocid
  vcn_id            = oci_core_vcn.dineos.id
  cidr_block        = "10.0.1.0/24"
  display_name      = "dineos-public"
  dns_label         = "public"
  route_table_id    = oci_core_route_table.dineos.id
  security_list_ids = [oci_core_security_list.dineos.id]
}

resource "oci_core_instance" "dineos" {
  compartment_id      = var.compartment_ocid
  availability_domain = data.oci_identity_availability_domains.ads.availability_domains[var.availability_domain_index].name
  display_name        = "dineos"
  shape               = local.shape

  shape_config {
    ocpus         = var.ocpus
    memory_in_gbs = var.memory_in_gbs
  }

  source_details {
    source_type             = "image"
    source_id               = data.oci_core_images.ubuntu.images[0].id
    boot_volume_size_in_gbs = var.boot_volume_gbs
  }

  create_vnic_details {
    subnet_id        = oci_core_subnet.dineos.id
    assign_public_ip = true
  }

  metadata = {
    ssh_authorized_keys = var.ssh_public_key
    user_data = base64encode(templatefile("${path.module}/cloud-init.yaml", {
      repo_url = var.repo_url
      repo_ref = var.repo_ref
    }))
  }

  # A new image or cloud-init must not silently replace the server (and its data volume).
  lifecycle {
    ignore_changes = [source_details[0].source_id, metadata["user_data"]]
  }
}

output "public_ip" {
  value       = oci_core_instance.dineos.public_ip
  description = "Point the three DNS A records here."
}

output "ssh" {
  value = "ssh ubuntu@${oci_core_instance.dineos.public_ip}"
}

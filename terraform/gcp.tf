# GCP side: trust domain gcp.poc.internal. One GCE VM runs the SPIRE server +
# agent (gcp_iit node attestation), Postgres and spiffe-helper.

resource "google_compute_network" "poc" {
  name                    = var.name_prefix
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "db" {
  name          = "${var.name_prefix}-db"
  ip_cidr_range = "10.43.1.0/24"
  network       = google_compute_network.poc.id
  region        = var.gcp_region
}

# Reserved before the VM so the AWS security group can reference it.
resource "google_compute_address" "db" {
  name   = "${var.name_prefix}-db"
  region = var.gcp_region
}

resource "google_compute_firewall" "ssh" {
  name          = "${var.name_prefix}-ssh"
  network       = google_compute_network.poc.name
  source_ranges = [var.admin_cidr]
  target_tags   = ["${var.name_prefix}-db"]
  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}

resource "google_compute_firewall" "from_aws" {
  name          = "${var.name_prefix}-from-aws"
  network       = google_compute_network.poc.name
  source_ranges = ["${aws_eip.app.public_ip}/32"]
  target_tags   = ["${var.name_prefix}-db"]
  allow {
    protocol = "tcp"
    # 5432: Postgres (mTLS with SVIDs only). 8443: SPIFFE bundle endpoint.
    ports = ["5432", "8443"]
  }
}

# The gcp_iit server attestor fetches instance metadata to verify the agent.
resource "google_service_account" "db" {
  account_id   = "${var.name_prefix}-db"
  display_name = "SPIFFE POC database VM"
}

resource "google_project_iam_member" "db_compute_viewer" {
  project = var.gcp_project
  role    = "roles/compute.viewer"
  member  = "serviceAccount:${google_service_account.db.email}"
}

resource "google_compute_instance" "db" {
  name         = "${var.name_prefix}-db"
  machine_type = var.gcp_machine_type
  zone         = var.gcp_zone
  tags         = ["${var.name_prefix}-db"]

  boot_disk {
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
      size  = 30
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.db.id
    access_config {
      nat_ip = google_compute_address.db.address
    }
  }

  shielded_instance_config {
    enable_secure_boot = true
  }

  service_account {
    email  = google_service_account.db.email
    scopes = ["cloud-platform"]
  }

  metadata = {
    ssh-keys = "ubuntu:${var.ssh_public_key}"
    startup-script = templatefile("${path.module}/templates/boot.sh.tftpl", {
      repo_url  = var.repo_url
      repo_ref  = var.repo_ref
      node_role = "gcp"
      node_env = {
        GCP_PROJECT = var.gcp_project
        NODE_NAME   = "${var.name_prefix}-db"
        PEER_IP     = aws_eip.app.public_ip
      }
    })
  }
}

variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "gcp_project" {
  type        = string
  description = "GCP project ID to deploy into"
}

variable "gcp_region" {
  type    = string
  default = "us-east4"
}

variable "gcp_zone" {
  type    = string
  default = "us-east4-a"
}

variable "admin_cidr" {
  type        = string
  description = "Your public IP in CIDR form (x.x.x.x/32). Only this range can reach SSH and the web app."
  validation {
    condition     = can(cidrnetmask(var.admin_cidr)) && var.admin_cidr != "0.0.0.0/0"
    error_message = "Set admin_cidr to your own address, e.g. 203.0.113.7/32."
  }
}

variable "ssh_public_key" {
  type        = string
  description = "SSH public key (contents, not path) for the ubuntu user on both VMs"
}

variable "repo_url" {
  type        = string
  description = "Git URL of this POC repository; the VMs clone it at boot"
}

variable "repo_ref" {
  type        = string
  default     = "main"
  description = "Branch, tag or commit to deploy"
}

variable "aws_instance_type" {
  type    = string
  default = "t3.large" # builds the Dogwood sidecar at boot; t3.medium works but is slow
}

variable "gcp_machine_type" {
  type    = string
  default = "e2-standard-2"
}

variable "name_prefix" {
  type    = string
  default = "spiffe-poc"
}

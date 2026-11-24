output "aws_app_ip" {
  value = aws_eip.app.public_ip
}

output "gcp_db_ip" {
  value = google_compute_address.db.address
}

output "web_app_url" {
  value = "http://${aws_eip.app.public_ip}:8080"
}

output "next_steps" {
  value = <<-EOT
    1. Wait ~10 minutes for both VMs to finish booting (cloud-init / startup script).
    2. Federate the two trust domains (one-time bundle exchange):
         ./deploy/federate.sh ubuntu@${aws_eip.app.public_ip} ubuntu@${google_compute_address.db.address}
    3. Open http://${aws_eip.app.public_ip}:8080 and run the agent:
         ssh ubuntu@${aws_eip.app.public_ip} sudo /opt/spiffe-poc/deploy/agent.sh GetBalance --for alice --account ACC-100
  EOT
}

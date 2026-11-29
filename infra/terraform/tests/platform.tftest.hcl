mock_provider "aws" {
  mock_data "aws_caller_identity" { defaults = { account_id = "123456789012" } }
  mock_data "aws_availability_zones" {
    defaults = { names = ["ap-south-1a", "ap-south-1b", "ap-south-1c"] }
  }
  mock_resource "aws_eks_cluster" {
    defaults = {
      arn        = "arn:aws:eks:ap-south-1:123456789012:cluster/orbit-production"
      identity   = [{ oidc = [{ issuer = "https://oidc.eks.ap-south-1.amazonaws.com/id/EXAMPLE" }] }]
      vpc_config = { cluster_security_group_id = "sg-0123456789abcdef0" }
    }
  }
  mock_resource "aws_kms_key" {
    defaults = { arn = "arn:aws:kms:ap-south-1:123456789012:key/11111111-2222-3333-4444-555555555555" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/mock-role" }
  }
  mock_resource "aws_iam_openid_connect_provider" {
    defaults = { arn = "arn:aws:iam::123456789012:oidc-provider/oidc.eks.ap-south-1.amazonaws.com/id/EXAMPLE" }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = { arn = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:orbit-database-ABCDEF" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:ap-south-1:123456789012:orbit-production-operations" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:ap-south-1:123456789012:log-group:orbit" }
  }
  mock_resource "aws_db_instance" {
    defaults = {
      arn = "arn:aws:rds:ap-south-1:123456789012:db:orbit"
      master_user_secret = [{
        kms_key_id    = "arn:aws:kms:ap-south-1:123456789012:key/11111111-2222-3333-4444-555555555555"
        secret_arn    = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:rds-master-ABCDEF"
        secret_status = "active"
      }]
    }
  }
  mock_resource "aws_launch_template" {
    defaults = { id = "lt-0123456789abcdef0", latest_version = 1 }
  }
  mock_resource "aws_eks_node_group" {
    defaults = {
      arn = "arn:aws:eks:ap-south-1:123456789012:nodegroup/orbit-production/application/0123456789"
      resources = [{
        autoscaling_groups              = [{ name = "eks-application-0123456789" }]
        remote_access_security_group_id = "sg-0123456789abcdef0"
      }]
    }
  }
}
mock_provider "tls" {
  mock_data "tls_certificate" { defaults = { certificates = [{ sha1_fingerprint = "0123456789012345678901234567890123456789" }] } }
}
variables {
  environment            = "production"
  owner                  = "platform-test"
  kubernetes_version     = "1.36"
  administrator_role_arn = "arn:aws:iam::123456789012:role/PlatformAdministrator"
}
run "production_security_and_availability" {
  command = plan
  assert {
    condition     = aws_eks_cluster.this.vpc_config[0].endpoint_private_access && !aws_eks_cluster.this.vpc_config[0].endpoint_public_access
    error_message = "EKS must default to private API access."
  }
  assert {
    condition     = !aws_eks_cluster.this.access_config[0].bootstrap_cluster_creator_admin_permissions
    error_message = "Cluster-creator implicit administrator must be disabled."
  }
  assert {
    condition     = aws_db_instance.this.multi_az && aws_db_instance.this.storage_encrypted && !aws_db_instance.this.publicly_accessible && aws_db_instance.this.deletion_protection
    error_message = "Production database must be private, encrypted, Multi-AZ and deletion protected."
  }
  assert {
    condition     = aws_db_instance.this.manage_master_user_password && aws_db_instance.this.backup_retention_period >= 14 && !aws_db_instance.this.skip_final_snapshot
    error_message = "Database credentials and recovery safeguards must be managed."
  }
  assert {
    condition     = length(aws_subnet.private) == 2 && length(aws_subnet.database) == 2 && length(aws_nat_gateway.this) == 2
    error_message = "Production must span two AZs with independent NAT paths."
  }
  assert {
    condition     = aws_db_parameter_group.this.parameter[*].name == tolist(["rds.force_ssl"])
    error_message = "RDS must require TLS."
  }
  assert {
    condition     = aws_kms_key.platform.enable_key_rotation && aws_secretsmanager_secret.application.recovery_window_in_days == 30
    error_message = "Encryption-key rotation and secret recovery must be enabled."
  }
  assert {
    condition     = one(aws_backup_plan.database.rule).lifecycle[0].delete_after == 35
    error_message = "Managed backup retention must be 35 days."
  }
  assert {
    condition     = aws_launch_template.nodes.metadata_options[0].http_tokens == "required" && aws_launch_template.nodes.metadata_options[0].http_put_response_hop_limit == 1
    error_message = "Node IMDSv2 must be required and isolated from ordinary pods."
  }
  assert {
    condition     = jsondecode(aws_eks_addon.cni.configuration_values).enableNetworkPolicy == "true"
    error_message = "EKS CNI network-policy enforcement must be enabled."
  }
}
run "staging_cost_profile" {
  command = plan
  variables {
    environment = "staging"
    nat_per_az  = false
  }
  assert {
    condition     = !aws_db_instance.this.multi_az && aws_db_instance.this.backup_retention_period == 7 && length(aws_nat_gateway.this) == 1
    error_message = "Staging cost profile must remain deliberate and distinct."
  }
  assert {
    condition     = output.namespace == "orbit-staging"
    error_message = "Staging credentials must target only its namespace."
  }
}
run "reject_public_api_to_everyone" {
  command = plan
  variables { public_endpoint_cidrs = ["0.0.0.0/0"] }
  expect_failures = [var.public_endpoint_cidrs]
}
run "reject_unknown_environment" {
  command = plan
  variables { environment = "sandbox" }
  expect_failures = [var.environment]
}

run "reject_production_single_nat" {
  command = plan
  variables { nat_per_az = false }
  expect_failures = [var.nat_per_az]
}
run "reject_zero_nodes" {
  command = plan
  variables { node_min = 0 }
  expect_failures = [var.node_min]
}
run "event_queue_durability" {
  command = plan
  assert {
    condition     = aws_sqs_queue.orders.sqs_managed_sse_enabled && aws_sqs_queue.dead_letters.sqs_managed_sse_enabled && aws_sqs_queue.orders.visibility_timeout_seconds == 30
    error_message = "Event transport must encrypt messages and keep an explicit visibility timeout."
  }
  assert {
    condition     = aws_sqs_queue.dead_letters.message_retention_seconds > aws_sqs_queue.orders.message_retention_seconds
    error_message = "DLQ retention must exceed source queue retention."
  }
}

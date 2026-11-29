resource "aws_security_group" "database" {
  name        = "${local.name}-database"
  description = "PostgreSQL from EKS node security group only"
  vpc_id      = aws_vpc.this.id
}
resource "aws_vpc_security_group_ingress_rule" "database" {
  security_group_id            = aws_security_group.database.id
  referenced_security_group_id = aws_eks_cluster.this.vpc_config[0].cluster_security_group_id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
}
resource "aws_db_subnet_group" "this" {
  name       = local.name
  subnet_ids = aws_subnet.database[*].id
}
resource "aws_db_parameter_group" "this" {
  name   = "${local.name}-postgres${var.postgres_major_version}"
  family = "postgres${var.postgres_major_version}"
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
}
resource "aws_db_instance" "this" {
  identifier                      = local.name
  engine                          = "postgres"
  engine_version                  = var.postgres_major_version
  instance_class                  = var.database_instance_class
  db_name                         = "orbit"
  username                        = "platform_admin"
  manage_master_user_password     = true
  master_user_secret_kms_key_id   = aws_kms_key.platform.arn
  allocated_storage               = 20
  max_allocated_storage           = 100
  storage_type                    = "gp3"
  storage_encrypted               = true
  kms_key_id                      = aws_kms_key.platform.arn
  multi_az                        = var.environment == "production"
  publicly_accessible             = false
  db_subnet_group_name            = aws_db_subnet_group.this.name
  vpc_security_group_ids          = [aws_security_group.database.id]
  parameter_group_name            = aws_db_parameter_group.this.name
  backup_retention_period         = var.environment == "production" ? 14 : 7
  backup_window                   = "19:00-20:00"
  maintenance_window              = "sun:21:00-sun:22:00"
  deletion_protection             = var.environment == "production"
  skip_final_snapshot             = false
  final_snapshot_identifier       = "${local.name}-final"
  auto_minor_version_upgrade      = true
  enabled_cloudwatch_logs_exports = ["postgresql", "upgrade"]
  copy_tags_to_snapshot           = true
}
resource "aws_secretsmanager_secret" "application" {
  name                    = "${local.name}/database"
  kms_key_id              = aws_kms_key.platform.arn
  recovery_window_in_days = 30
  description             = "Application DB credential; provision value out of Terraform state"
}
resource "aws_iam_role" "secrets" {
  name               = "${local.name}-secret-reader"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Federated = aws_iam_openid_connect_provider.cluster.arn }, Action = "sts:AssumeRoleWithWebIdentity", Condition = { StringEquals = { "${local.oidc_host}:sub" = "system:serviceaccount:${local.namespace}:orbit-secrets", "${local.oidc_host}:aud" = "sts.amazonaws.com" } } }] })
}
resource "aws_iam_role_policy" "secrets" {
  role = aws_iam_role.secrets.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"], Resource = aws_secretsmanager_secret.application.arn },
    { Effect = "Allow", Action = ["kms:Decrypt"], Resource = aws_kms_key.platform.arn, Condition = { StringEquals = { "kms:ViaService" = "secretsmanager.${var.region}.amazonaws.com" } } }
  ] })
}
resource "aws_backup_vault" "database" {
  name        = local.name
  kms_key_arn = aws_kms_key.platform.arn
}
resource "aws_iam_role" "backup" {
  name               = "${local.name}-backup"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Service = "backup.amazonaws.com" }, Action = "sts:AssumeRole" }] })
}
resource "aws_iam_role_policy_attachment" "backup" {
  role       = aws_iam_role.backup.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSBackupServiceRolePolicyForBackup"
}
resource "aws_backup_plan" "database" {
  name = local.name
  rule {
    rule_name         = "daily-database"
    target_vault_name = aws_backup_vault.database.name
    schedule          = "cron(0 18 * * ? *)"
    start_window      = 60
    completion_window = 180
    lifecycle { delete_after = 35 }
  }
}
resource "aws_backup_selection" "database" {
  name         = "orders-postgres"
  plan_id      = aws_backup_plan.database.id
  iam_role_arn = aws_iam_role.backup.arn
  resources    = [aws_db_instance.this.arn]
  depends_on   = [aws_iam_role_policy_attachment.backup]
}

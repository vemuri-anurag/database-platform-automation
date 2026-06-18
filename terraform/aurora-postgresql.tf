terraform {
  required_version = ">= 1.6.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.5"
    }
  }
}

# ---------------------------------------------------------------------------
# Aurora PostgreSQL cluster, production-grade defaults.
# Designed to be the module a developer calls when they need a new
# managed database, without needing to know the right combination of
# Aurora settings to make it production-ready.
# ---------------------------------------------------------------------------

resource "aws_rds_cluster" "this" {
  cluster_identifier      = var.cluster_name
  engine                  = "aurora-postgresql"
  engine_version          = var.engine_version
  database_name           = var.database_name
  master_username         = "dbadmin"
  manage_master_user_password = true  # Secrets Manager rotation, no static passwords

  db_subnet_group_name    = aws_db_subnet_group.this.name
  vpc_security_group_ids  = [aws_security_group.aurora.id]

  # Encryption at rest -- non-negotiable for any database holding
  # user data. Uses AWS-managed key by default; override kms_key_id
  # for customer-managed keys if compliance requires it.
  storage_encrypted = true

  # Automated backups with configurable retention. Default 7 days
  # covers the common "something went wrong last week" scenario.
  backup_retention_period   = var.backup_retention_days
  preferred_backup_window   = "02:00-03:00"
  copy_tags_to_snapshot     = true

  # Deletion protection prevents accidental terraform destroy in
  # production. Must be explicitly disabled before a cluster can
  # be deleted, which provides a meaningful human checkpoint.
  deletion_protection = var.environment == "production" ? true : false

  # Enable enhanced monitoring and Performance Insights for
  # production query-level observability.
  enabled_cloudwatch_logs_exports = ["postgresql"]

  skip_final_snapshot       = var.environment == "production" ? false : true
  final_snapshot_identifier = "${var.cluster_name}-final-${formatdate("YYYY-MM-DD", timestamp())}"

  tags = {
    Environment = var.environment
    ManagedBy   = "terraform"
    Team        = var.team
    CostCentre  = var.cost_centre
  }
}

resource "aws_rds_cluster_instance" "this" {
  count = var.instance_count

  identifier         = "${var.cluster_name}-${count.index}"
  cluster_identifier = aws_rds_cluster.this.id
  instance_class     = var.instance_class
  engine             = aws_rds_cluster.this.engine
  engine_version     = aws_rds_cluster.this.engine_version

  performance_insights_enabled    = true
  performance_insights_retention_period = 7
  monitoring_interval             = 60  # enhanced monitoring
  monitoring_role_arn             = aws_iam_role.rds_monitoring.arn

  auto_minor_version_upgrade = true
}

# ---------------------------------------------------------------------------
# Subnet group: Aurora needs subnets in at least 2 AZs for Multi-AZ.
# ---------------------------------------------------------------------------

resource "aws_db_subnet_group" "this" {
  name       = "${var.cluster_name}-subnet-group"
  subnet_ids = var.subnet_ids
}

# ---------------------------------------------------------------------------
# Security group: allow only specific source security groups, never 0.0.0.0/0.
# The application's security group is the only allowed source.
# ---------------------------------------------------------------------------

resource "aws_security_group" "aurora" {
  name        = "${var.cluster_name}-aurora-sg"
  description = "Allow PostgreSQL access from application security group only"
  vpc_id      = var.vpc_id

  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [var.application_security_group_id]
    description     = "PostgreSQL from application layer only"
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ---------------------------------------------------------------------------
# IAM role for enhanced monitoring.
# ---------------------------------------------------------------------------

resource "aws_iam_role" "rds_monitoring" {
  name = "${var.cluster_name}-rds-monitoring"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "monitoring.rds.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "rds_monitoring" {
  role       = aws_iam_role.rds_monitoring.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonRDSEnhancedMonitoringRole"
}

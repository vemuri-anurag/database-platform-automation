variable "cluster_name" {
  description = "Name for the Aurora cluster and related resources"
  type        = string
}

variable "database_name" {
  description = "Initial database name to create"
  type        = string
}

variable "engine_version" {
  description = "Aurora PostgreSQL engine version"
  type        = string
  default     = "15.4"
}

variable "instance_class" {
  description = "RDS instance class for cluster instances"
  type        = string
  default     = "db.r6g.large"
}

variable "instance_count" {
  description = "Number of Aurora instances (writer + readers). Minimum 2 for Multi-AZ."
  type        = number
  default     = 2
}

variable "vpc_id" {
  description = "VPC ID for the security group"
  type        = string
}

variable "subnet_ids" {
  description = "Subnet IDs for the DB subnet group (minimum 2 AZs)"
  type        = list(string)
}

variable "application_security_group_id" {
  description = "Security group ID of the application layer. Only this SG is allowed to connect to the database."
  type        = string
}

variable "backup_retention_days" {
  description = "Number of days to retain automated backups"
  type        = number
  default     = 7
}

variable "environment" {
  description = "Environment name (dev, staging, production)"
  type        = string
}

variable "team" {
  description = "Owning team (used for tagging and cost allocation)"
  type        = string
}

variable "cost_centre" {
  description = "Cost centre code for billing allocation"
  type        = string
}

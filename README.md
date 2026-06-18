# Database Platform Automation: Aurora PostgreSQL + Self-Service Provisioning + Health Monitoring

A Terraform module for provisioning production-ready Aurora PostgreSQL clusters with sensible defaults, paired with a Python health check tool that runs as a scheduled Kubernetes job to proactively detect connection pool exhaustion, replication lag, and slow queries.

## Why this project exists

Database problems are disproportionately responsible for production incidents compared to most other infrastructure components, and they tend to manifest in ways that are harder to diagnose than typical application failures. Connection pool exhaustion looks like application timeouts with no obvious cause. Replication lag causes stale reads that produce subtle, hard-to-reproduce bugs. Slow queries cause cascading lock waits that eventually make an entire service appear hung. This project addresses all three with both a solid provisioning baseline and automated ongoing health monitoring.

## Terraform: Aurora PostgreSQL module ([`terraform/`](./terraform))

A Terraform module for provisioning a production-grade Aurora PostgreSQL cluster that teams can call without needing to know the right combination of 20+ Aurora settings. The defaults encode real production decisions:

- **Managed master password via Secrets Manager** (`manage_master_user_password = true`) — no static database passwords in Terraform state or environment variables. AWS handles rotation automatically.
- **Deletion protection enabled in production** — requires an explicit, deliberate Terraform change to disable before a production cluster can be destroyed. Not a perfect safeguard, but a meaningful human checkpoint that has saved production databases from `terraform destroy` accidents.
- **Security group restricts access to the application layer only** — not a broad VPC CIDR block. The database can only be reached from the application's security group, making lateral movement significantly harder if another component is compromised.
- **Enhanced monitoring and Performance Insights enabled from creation** — query-level observability available from day one rather than retrofitted after the first slow-query incident.
- **`skip_final_snapshot = false` in production** — a final snapshot is taken before any cluster deletion, providing a last-resort recovery option even if automated backups have already aged out.

## Python health check: [`scripts/db_health_check.py`](./scripts/db_health_check.py)

Checks three health dimensions that standard CloudWatch/RDS metrics don't surface clearly:

- **Connection pool utilisation** (`pg_stat_activity`) — catches pool exhaustion before it causes connection timeouts. Also flags `idle in transaction` connections specifically, which hold locks and prevent autovacuum from running, a common, subtle source of gradual performance degradation.
- **Replication lag** (`pg_stat_replication`) — catches lag building on read replicas before it causes stale reads to surface as user-facing data consistency issues.
- **Slow running queries** (`pg_stat_activity` duration filter) — identifies queries running longer than a configurable threshold, which in an OLTP database almost always signals a missing index, a lock wait, or a runaway query.

## Kubernetes CronJob: [`k8s-manifests/db-health-cronjob.yaml`](./k8s-manifests/db-health-cronjob.yaml)

Runs the health check every 5 minutes as a Kubernetes CronJob, with credentials sourced from the same `ExternalSecret`-managed Kubernetes Secret used by the application (see [secrets-management-vault](https://github.com/vemuri-anurag/secrets-management-vault)). `concurrencyPolicy: Forbid` ensures runs don't stack if a check takes longer than expected.

## Usage

```bash
# Provision a new Aurora cluster
terraform init
terraform apply \
  -var="cluster_name=payments-db" \
  -var="database_name=payments" \
  -var="team=payments" \
  -var="cost_centre=FIN-001" \
  -var="environment=production" \
  -var="vpc_id=vpc-xxx" \
  -var="subnet_ids=[\"subnet-a\",\"subnet-b\"]" \
  -var="application_security_group_id=sg-xxx"

# Run health check manually
DB_USERNAME=dbadmin DB_PASSWORD=secret python scripts/db_health_check.py \
  --host my-cluster.cluster.us-east-1.rds.amazonaws.com \
  --database payments

# Deploy scheduled health check
kubectl apply -f k8s-manifests/db-health-cronjob.yaml
```

## What this doesn't cover (by design)

Schema migration management (tools like Flyway or Liquibase), database-level backup testing (covered in [backup-disaster-recovery](https://github.com/vemuri-anurag/backup-disaster-recovery)), and read/write traffic splitting between the Aurora writer and reader endpoints — all practical next additions to this pattern.

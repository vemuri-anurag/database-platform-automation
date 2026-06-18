#!/usr/bin/env python3
"""
db_health_check.py

Validates production PostgreSQL/Aurora database health across three
dimensions: connection pool utilisation, replication lag (for read
replicas), and query performance (slow query detection).

Designed to run as a scheduled job (CronJob in Kubernetes) rather
than just as a one-off diagnostic, so connection pool exhaustion or
replication lag that builds slowly over hours is caught proactively
rather than when it's already causing user-facing errors.

Usage:
    python db_health_check.py --host mydb.cluster.us-east-1.rds.amazonaws.com \
        --database myapp --port 5432
    
    Credentials via environment variables:
    DB_USERNAME, DB_PASSWORD (or use IAM authentication for RDS)
"""

import argparse
import os
import sys
from dataclasses import dataclass

try:
    import psycopg2
    import psycopg2.extras
except ImportError:
    print("psycopg2 not installed. Run: pip install psycopg2-binary")
    sys.exit(1)


@dataclass
class HealthCheck:
    name: str
    status: str   # "OK", "WARNING", "CRITICAL"
    detail: str
    value: float = 0.0


def check_connection_pool(conn) -> HealthCheck:
    """
    Checks pg_stat_activity to understand connection pool utilisation.
    Connection pool exhaustion is one of the most common silent failure
    modes for PostgreSQL under load: new connections start timing out,
    application errors spike, and the root cause (connections not being
    returned to the pool) often isn't immediately obvious from standard
    metrics.
    """
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""
            SELECT
                count(*) FILTER (WHERE state = 'active') as active_connections,
                count(*) FILTER (WHERE state = 'idle') as idle_connections,
                count(*) FILTER (WHERE state = 'idle in transaction') as idle_in_transaction,
                (SELECT setting::int FROM pg_settings WHERE name = 'max_connections') as max_connections
            FROM pg_stat_activity
            WHERE datname = current_database()
        """)
        row = dict(cur.fetchone())

    total = row["active_connections"] + row["idle_connections"] + row["idle_in_transaction"]
    max_conn = row["max_connections"]
    utilisation = total / max_conn

    # Idle-in-transaction connections are particularly concerning --
    # they hold locks and prevent autovacuum from running on affected rows.
    idle_in_txn = row["idle_in_transaction"]

    if utilisation > 0.9 or idle_in_txn > 5:
        status = "CRITICAL"
    elif utilisation > 0.7 or idle_in_txn > 2:
        status = "WARNING"
    else:
        status = "OK"

    return HealthCheck(
        name="connection_pool",
        status=status,
        detail=(
            f"active={row['active_connections']}, idle={row['idle_connections']}, "
            f"idle_in_transaction={idle_in_txn}, "
            f"utilisation={utilisation:.1%} of {max_conn} max connections"
        ),
        value=utilisation,
    )


def check_replication_lag(conn) -> HealthCheck:
    """
    Checks replication lag on read replicas.
    On Aurora, the writer sends WAL to replicas asynchronously, and
    lag can build under heavy write load. Queries routed to a lagging
    read replica see stale data, which can cause subtle bugs that are
    hard to diagnose (results that 'should' have changed haven't yet).
    """
    with conn.cursor() as cur:
        cur.execute("""
            SELECT
                client_addr,
                state,
                EXTRACT(EPOCH FROM (now() - write_lag)) as write_lag_seconds,
                EXTRACT(EPOCH FROM (now() - replay_lag)) as replay_lag_seconds
            FROM pg_stat_replication
        """)
        replicas = cur.fetchall()

    if not replicas:
        return HealthCheck(
            name="replication_lag",
            status="OK",
            detail="No replicas found (this may be expected on a read replica or single-node cluster)",
        )

    max_lag = max((r[3] or 0) for r in replicas)

    if max_lag > 30:
        status = "CRITICAL"
    elif max_lag > 5:
        status = "WARNING"
    else:
        status = "OK"

    return HealthCheck(
        name="replication_lag",
        status=status,
        detail=f"max replay lag across {len(replicas)} replica(s): {max_lag:.1f}s",
        value=max_lag,
    )


def check_slow_queries(conn, threshold_seconds: float = 5.0) -> HealthCheck:
    """
    Finds currently-running queries exceeding the threshold duration.
    A query that's been running for 5+ seconds in a production OLTP
    database is almost always either a missing index, a lock wait,
    or a runaway query that should be investigated.
    """
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""
            SELECT
                pid,
                state,
                EXTRACT(EPOCH FROM (now() - query_start)) as duration_seconds,
                left(query, 100) as query_preview
            FROM pg_stat_activity
            WHERE state = 'active'
              AND query_start < now() - interval '%s seconds'
              AND query NOT LIKE '%%pg_stat_activity%%'
            ORDER BY duration_seconds DESC
        """, (threshold_seconds,))
        slow_queries = [dict(r) for r in cur.fetchall()]

    if len(slow_queries) > 5:
        status = "CRITICAL"
    elif len(slow_queries) > 0:
        status = "WARNING"
    else:
        status = "OK"

    detail = f"{len(slow_queries)} queries running longer than {threshold_seconds}s"
    if slow_queries:
        worst = slow_queries[0]
        detail += f"; longest: {worst['duration_seconds']:.0f}s (pid {worst['pid']})"

    return HealthCheck(name="slow_queries", status=status, detail=detail, value=len(slow_queries))


def main() -> None:
    parser = argparse.ArgumentParser(description="PostgreSQL/Aurora health check")
    parser.add_argument("--host", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--slow-query-threshold", type=float, default=5.0)
    args = parser.parse_args()

    username = os.environ.get("DB_USERNAME", "dbadmin")
    password = os.environ.get("DB_PASSWORD", "")

    try:
        conn = psycopg2.connect(
            host=args.host,
            database=args.database,
            user=username,
            password=password,
            port=args.port,
            connect_timeout=5,
        )
    except psycopg2.OperationalError as e:
        print(f"CRITICAL: Cannot connect to database: {e}")
        sys.exit(2)

    checks = [
        check_connection_pool(conn),
        check_replication_lag(conn),
        check_slow_queries(conn, args.slow_query_threshold),
    ]

    conn.close()

    print(f"\nDatabase Health Check: {args.host}/{args.database}")
    print("=" * 60)

    exit_code = 0
    for check in checks:
        symbol = {"OK": "✓", "WARNING": "⚠", "CRITICAL": "✗"}.get(check.status, "?")
        print(f"  [{symbol}] {check.name}: {check.status} — {check.detail}")
        if check.status == "CRITICAL":
            exit_code = 2
        elif check.status == "WARNING" and exit_code < 2:
            exit_code = 1

    print()
    overall = {0: "HEALTHY", 1: "DEGRADED", 2: "UNHEALTHY"}[exit_code]
    print(f"Overall: {overall}")
    sys.exit(exit_code)


if __name__ == "__main__":
    main()

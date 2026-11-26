#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Inspect the catalog and test SQL routing from an OpenTenBase coordinator."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from functools import partial
import json
import os
import re
import subprocess


CATALOG_SQL = """
SELECT pg_catalog.json_build_object(
    'version', pg_catalog.version(),
    'coordinator', pg_catalog.current_setting('pgxc_node_name'),
    'read_only', pg_catalog.current_setting('transaction_read_only') = 'on',
    'nodes', COALESCE(
        (SELECT pg_catalog.json_agg(n ORDER BY node_type, node_name, node_host, node_port)
         FROM (
             SELECT node_name, node_type, node_host, node_port
             FROM pg_catalog.pgxc_node
         ) AS n),
        '[]'::pg_catalog.json
    )
)
"""

EXIT_CODES = {"ok": 0, "inventory_only": 0, "degraded": 1, "error": 2}
SQLSTATE = re.compile(r"(?m)^[^:\r\n]+:[ \t]+(?:([0-9A-Z]{5}):|\(([0-9A-Z]{5})\))")


class CheckError(RuntimeError):
    def __init__(self, reason, psql_exit=None, sqlstate=None):
        super().__init__(reason)
        self.detail = {"reason": reason}
        if psql_exit is not None:
            self.detail["psql_exit"] = psql_exit
        if sqlstate is not None:
            self.detail["sqlstate"] = sqlstate


def query_psql(psql, timeout, sql):
    env = os.environ.copy()
    options = env.get("PGOPTIONS", "")
    env["PGOPTIONS"] = (
        f"{options} -c default_transaction_read_only=on -c statement_timeout={timeout}s"
    ).strip()
    env["PGCLIENTENCODING"] = "UTF8"

    command = [psql, "-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=verbose", "-c", sql]
    try:
        result = subprocess.run(
            command,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise CheckError("psql_not_found") from exc
    except OSError as exc:
        raise CheckError("psql_start_failed") from exc
    except subprocess.TimeoutExpired as exc:
        raise CheckError("timeout") from exc
    if result.returncode:
        diagnostic = result.stderr.decode("utf-8", errors="replace")
        match = SQLSTATE.search(diagnostic)
        sqlstate = (match.group(1) or match.group(2)) if match else None
        if result.returncode == 2:
            reason = "connection_failed"
        elif sqlstate == "42501":
            reason = "permission_denied"
        else:
            reason = "psql_failed"
        raise CheckError(reason, result.returncode, sqlstate)
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise CheckError("invalid_output") from exc


def catalog_is_valid(catalog):
    if (
        not isinstance(catalog, dict)
        or not isinstance(catalog.get("version"), str)
        or not isinstance(catalog.get("coordinator"), str)
        or not isinstance(catalog.get("nodes"), list)
    ):
        return False

    return all(
        isinstance(node, dict)
        and isinstance(node.get("node_name"), str)
        and bool(node["node_name"])
        and isinstance(node.get("node_type"), str)
        and isinstance(node.get("node_host"), str)
        and type(node.get("node_port")) is int
        for node in catalog["nodes"]
    )


def probe_datanode(run_query, name):
    identifier = '"' + name.replace('"', '""') + '"'
    sql = (
        f"EXECUTE DIRECT ON ({identifier}) "
        "'SELECT pg_catalog.to_json(pg_catalog.current_setting(''pgxc_node_name''))'"
    )
    probe = {"node_name": name, "status": "failed"}
    try:
        reported_name = run_query(sql)
        if not isinstance(reported_name, str):
            raise CheckError("invalid_output")
        probe["reported_name"] = reported_name
        if reported_name != name:
            raise CheckError("node_name_mismatch")
    except CheckError as exc:
        probe.update(exc.detail)
    else:
        probe["status"] = "passed"
    return probe


def inspect_cluster(run_query, inventory_only=False):
    report = {
        "schema_version": 1,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "error",
        "nodes": [],
        "dn_probes": [],
    }
    try:
        catalog = run_query(CATALOG_SQL)
        if not catalog_is_valid(catalog):
            raise CheckError("invalid_output")
        for key in ("version", "coordinator", "read_only", "nodes"):
            report[key] = catalog.get(key)
        if catalog.get("read_only") is not True:
            raise CheckError("read_only_required")
        if not any(
            node["node_type"] == "C" and node["node_name"] == catalog["coordinator"]
            for node in catalog["nodes"]
        ):
            raise CheckError("coordinator_required")
        if inventory_only:
            report["status"] = "inventory_only"
            return report

        names = [
            node["node_name"] for node in catalog["nodes"] if node["node_type"] == "D"
        ]
        if not names:
            raise CheckError("no_data_nodes")

        for name, count in Counter(names).items():
            if count > 1:
                report["dn_probes"].append(
                    {"node_name": name, "status": "failed", "reason": "ambiguous_node_name"}
                )
            else:
                report["dn_probes"].append(probe_datanode(run_query, name))
    except CheckError as exc:
        report["error"] = exc.detail
    else:
        passed = all(probe["status"] == "passed" for probe in report["dn_probes"])
        report["status"] = "ok" if passed else "degraded"
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Inspect an OpenTenBase coordinator using libpq connection settings."
    )
    parser.add_argument("--psql", default="psql", help="path to the psql executable")
    parser.add_argument("--timeout", type=int, default=5, help="seconds per psql call")
    parser.add_argument(
        "--inventory-only", action="store_true", help="read topology without probing data nodes"
    )
    args = parser.parse_args(argv)
    if args.timeout < 1:
        parser.error("--timeout must be a positive integer")

    run_query = partial(query_psql, args.psql, args.timeout)
    report = inspect_cluster(run_query, args.inventory_only)
    print(json.dumps(report, indent=2))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())

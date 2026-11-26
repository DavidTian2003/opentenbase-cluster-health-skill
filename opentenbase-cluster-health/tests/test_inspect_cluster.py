# SPDX-License-Identifier: BSD-3-Clause
import contextlib
import io
import json
import subprocess
import unittest
from unittest.mock import Mock, patch

from scripts import inspect_cluster as health


def catalog(*datanode_names):
    nodes = [
        {"node_name": "cn1", "node_type": "C", "node_host": "cn", "node_port": 11003},
        {"node_name": "gtm1", "node_type": "G", "node_host": "cn", "node_port": 11000},
    ]
    nodes.extend(
        {"node_name": name, "node_type": "D", "node_host": f"dn{i}", "node_port": 11006}
        for i, name in enumerate(datanode_names, start=1)
    )
    return {
        "version": "OpenTenBase test fixture",
        "coordinator": "cn1",
        "read_only": True,
        "nodes": nodes,
    }


class InspectClusterTest(unittest.TestCase):
    def test_probes_all_catalog_datanodes(self):
        run = Mock(side_effect=[catalog("dn1", "dn2"), "dn1", "dn2"])
        report = health.inspect_cluster(run)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(len(report["nodes"]), 4)
        self.assertEqual(
            report["dn_probes"],
            [
                {"node_name": "dn1", "status": "passed", "reported_name": "dn1"},
                {"node_name": "dn2", "status": "passed", "reported_name": "dn2"},
            ],
        )
        self.assertEqual(run.call_count, 3)
        self.assertTrue(run.call_args_list[1][0][0].startswith('EXECUTE DIRECT ON ("dn1")'))

    def test_inventory_only_never_runs_remote_probe(self):
        run = Mock(return_value=catalog("dn1"))
        report = health.inspect_cluster(run, inventory_only=True)
        self.assertEqual(report["status"], "inventory_only")
        self.assertEqual(report["dn_probes"], [])
        run.assert_called_once_with(health.CATALOG_SQL)

    def test_probe_failure_preserves_results_from_other_nodes(self):
        run = Mock(side_effect=[catalog("dn1", "dn2"), health.CheckError("timeout"), "dn2"])
        report = health.inspect_cluster(run)
        self.assertEqual(report["status"], "degraded")
        self.assertEqual(report["dn_probes"][0]["reason"], "timeout")
        self.assertEqual(report["dn_probes"][1]["status"], "passed")

    def test_wrong_identity_is_degraded(self):
        run = Mock(side_effect=[catalog("dn1"), "dn2"])
        report = health.inspect_cluster(run)
        self.assertEqual(report["status"], "degraded")
        self.assertEqual(report["dn_probes"][0]["reason"], "node_name_mismatch")
        self.assertEqual(report["dn_probes"][0]["reported_name"], "dn2")

    def test_duplicate_dn_names_are_not_probed(self):
        run = Mock(return_value=catalog("dn1", "dn1"))
        report = health.inspect_cluster(run)
        self.assertEqual(report["status"], "degraded")
        self.assertEqual(report["dn_probes"][0]["reason"], "ambiguous_node_name")
        run.assert_called_once_with(health.CATALOG_SQL)

    def test_datanode_endpoint_is_rejected(self):
        data = catalog("dn1")
        data["coordinator"] = "dn1"
        run = Mock(return_value=data)
        report = health.inspect_cluster(run)
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["error"]["reason"], "coordinator_required")
        run.assert_called_once_with(health.CATALOG_SQL)

    def test_empty_dn_list_cannot_pass(self):
        run = Mock(return_value=catalog())
        report = health.inspect_cluster(run)
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["error"]["reason"], "no_data_nodes")

    def test_malformed_catalog_stops_before_probes(self):
        data = catalog("dn1")
        data["nodes"][0].pop("node_port")
        run = Mock(return_value=data)
        report = health.inspect_cluster(run)
        self.assertEqual(report["error"]["reason"], "invalid_output")
        run.assert_called_once_with(health.CATALOG_SQL)

    def test_read_only_mode_is_checked_first(self):
        data = catalog("dn1")
        data["read_only"] = False
        run = Mock(return_value=data)
        report = health.inspect_cluster(run)
        self.assertEqual(report["error"]["reason"], "read_only_required")
        run.assert_called_once_with(health.CATALOG_SQL)

    def test_quoted_name_remains_a_single_identifier(self):
        run = Mock(return_value='dn"blue')
        self.assertEqual(health.probe_datanode(run, 'dn"blue')["status"], "passed")
        self.assertTrue(run.call_args[0][0].startswith('EXECUTE DIRECT ON ("dn""blue")'))


class QueryPsqlTest(unittest.TestCase):
    @patch.object(health.subprocess, "run")
    def test_passes_read_only_timeout_and_noninteractive_options(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, stdout=b'"dn1"\n')
        with patch.dict(health.os.environ, {"PGOPTIONS": "-c application_name=health_test"}):
            self.assertEqual(health.query_psql("psql", 4, "SELECT 1"), "dn1")
        command, = run.call_args[0]
        kwargs = run.call_args[1]
        self.assertEqual(
            command,
            ["psql", "-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=verbose", "-c", "SELECT 1"],
        )
        self.assertEqual(kwargs["timeout"], 4)
        self.assertEqual(kwargs["env"]["PGCLIENTENCODING"], "UTF8")
        self.assertEqual(
            kwargs["env"]["PGOPTIONS"],
            "-c application_name=health_test -c default_transaction_read_only=on -c statement_timeout=4s",
        )

    @patch.object(health.subprocess, "run")
    def test_query_error_categories(self, run):
        cases = [
            (FileNotFoundError(), None, "psql_not_found"),
            (PermissionError(), None, "psql_start_failed"),
            (subprocess.TimeoutExpired(["psql"], 1), None, "timeout"),
            (None, subprocess.CompletedProcess([], 2, stdout=b"", stderr=b"connection refused"), "connection_failed"),
            (None, subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"ERROR:  42P01: missing relation"), "psql_failed"),
            (None, subprocess.CompletedProcess([], 0, stdout=b"not JSON"), "invalid_output"),
        ]
        for side_effect, result, reason in cases:
            with self.subTest(reason=reason):
                run.side_effect = side_effect
                run.return_value = result
                with self.assertRaises(health.CheckError) as caught:
                    health.query_psql("psql", 1, "SELECT 1")
                self.assertEqual(caught.exception.detail["reason"], reason)

    @patch.object(health.subprocess, "run")
    def test_psql_diagnostics_keep_sqlstate_without_raw_stderr(self, run):
        for diagnostic in (b"ERROR:  42501: denied", b"ERROR:  (42501) denied"):
            with self.subTest(diagnostic=diagnostic):
                run.return_value = subprocess.CompletedProcess([], 1, stdout=b"", stderr=diagnostic)
                with self.assertRaises(health.CheckError) as caught:
                    health.query_psql("psql", 3, "SELECT 1")
                self.assertEqual(
                    caught.exception.detail,
                    {"reason": "permission_denied", "psql_exit": 1, "sqlstate": "42501"},
                )

    @patch.object(health, "query_psql", side_effect=health.CheckError("connection_failed", 2))
    def test_cli_emits_one_json_record_on_connection_failure(self, _query):
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            exit_code = health.main([])
        self.assertEqual(exit_code, 2)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["error"], {"reason": "connection_failed", "psql_exit": 2})


if __name__ == "__main__":
    unittest.main()

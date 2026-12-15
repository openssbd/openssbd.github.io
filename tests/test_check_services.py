import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stderr
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yaml

from scripts import check_services


SERVICE = {
    "id": "ssbd",
    "name": "SSBD",
    "url": "https://example.test/",
    "expected_status": 204,
    "connect_timeout": 1.5,
    "timeout": 3,
}


def curl_result(exit_code=0, http_status=204, **measurements):
    metrics = {
        "response_code": http_status,
        "time_namelookup": 0.01,
        "time_connect": 0.02,
        "time_appconnect": 0.03,
        "time_total": 0.04,
        "remote_ip": "192.0.2.1",
        **measurements,
    }
    return subprocess.CompletedProcess(["curl"], exit_code, json.dumps(metrics), "")


class CheckServicesTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name) / "services.yml"
        self.output = Path(directory.name) / "status.json"
        self.args = [
            "--config", str(self.config), "--output", str(self.output), "--observer", "test",
        ]

    def write_config(self, config):
        self.config.write_text(yaml.safe_dump(config), encoding="utf-8")

    def test_status_classification(self):
        cases = [
            (0, 204, "reachable"),
            (0, 503, "degraded"),
            (0, None, "unknown"),
            (6, None, "unreachable"),
            (7, None, "unreachable"),
            (28, None, "unreachable"),
            (35, None, "unreachable"),
            (60, 302, "unreachable"),
            (47, 302, "unknown"),
            (1, 302, "unknown"),
        ]
        for exit_code, status_code, expected in cases:
            with self.subTest(exit_code=exit_code, http_status=status_code):
                self.assertEqual(
                    check_services.classify_status(exit_code, status_code, 204), expected
                )

    def test_invalid_configurations(self):
        configs = [
            None,
            {"services": []},
            {"services": "ssbd"},
            {"services": [None]},
            {"services": [SERVICE, SERVICE]},
            {"services": [{key: value for key, value in SERVICE.items() if key != "url"}]},
        ]
        for field, value in [
            ("id", " "),
            ("name", 42),
            ("url", "example.test"),
            ("url", "file:///tmp/example"),
            ("url", "https://example.test:invalid"),
            ("expected_status", 600),
            ("expected_status", True),
            ("connect_timeout", 0),
            ("connect_timeout", True),
            ("timeout", "3"),
            ("timeout", float("inf")),
            ("timeout", 0.0001),
        ]:
            configs.append({"services": [dict(SERVICE, **{field: value})]})

        for config in configs:
            with self.subTest(config=config):
                self.write_config(config)
                with self.assertRaises(ValueError):
                    check_services.load_services(self.config)

    @patch("scripts.check_services.subprocess.run")
    def test_invalid_yaml_fails_before_observation(self, run):
        self.config.write_text("services: [", encoding="utf-8")
        with redirect_stderr(io.StringIO()):
            self.assertNotEqual(check_services.main(self.args), 0)
        run.assert_not_called()
        self.assertFalse(self.output.exists())

    @patch("scripts.check_services.subprocess.run")
    def test_cli_writes_observations_for_all_services(self, run):
        other = dict(SERVICE, id="other", url="https://other.example.test/", expected_status=200)
        self.write_config({"services": [SERVICE, other]})
        run.side_effect = [
            curl_result(
                28, 0, remote_ip="", time_connect=0, time_appconnect=0, time_total=3,
                errormsg="Connection timed out",
            ),
            curl_result(http_status=200),
        ]

        self.assertEqual(check_services.main(self.args), 0)
        report = json.loads(self.output.read_text(encoding="utf-8"))
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["observer"], "test")
        self.assertTrue(report["observed_at"].endswith("Z"))
        observed_at = datetime.fromisoformat(report["observed_at"].replace("Z", "+00:00"))
        self.assertEqual(observed_at.utcoffset(), timedelta(0))
        first, second = report["services"]
        self.assertEqual(first, {
            "id": "ssbd",
            "name": "SSBD",
            "url": SERVICE["url"],
            "status": "unreachable",
            "http_status": None,
            "dns_lookup_seconds": 0.01,
            "tcp_connect_seconds": 0,
            "tls_handshake_seconds": 0,
            "total_seconds": 3,
            "remote_ip": None,
            "curl_exit_code": 28,
            "curl_error": "Connection timed out",
        })
        self.assertEqual(second, {
            "id": "other",
            "name": "SSBD",
            "url": other["url"],
            "status": "reachable",
            "http_status": 200,
            "dns_lookup_seconds": 0.01,
            "tcp_connect_seconds": 0.02,
            "tls_handshake_seconds": 0.03,
            "total_seconds": 0.04,
            "remote_ip": "192.0.2.1",
            "curl_exit_code": 0,
            "curl_error": None,
        })

        self.assertEqual(run.call_count, 2)
        for call, service in zip(run.call_args_list, (SERVICE, other)):
            command = call.args[0]
            self.assertEqual(command[:2], ["curl", "--disable"])
            self.assertEqual(command[command.index("--connect-timeout") + 1], "1.5")
            self.assertEqual(command[command.index("--max-time") + 1], "3")
            self.assertEqual(command[command.index("--write-out") + 1], "%{json}")
            self.assertEqual(command[command.index("--output") + 1], os.devnull)
            self.assertEqual(command[command.index("--url") + 1], service["url"])
            self.assertIn("--location", command)
            self.assertNotIn("--insecure", command)
            self.assertNotIn("--fail", command)

    @patch("scripts.check_services.subprocess.run")
    def test_unexpected_curl_failures_exit_nonzero_and_preserve_existing_output(self, run):
        self.write_config({"services": [SERVICE]})
        self.output.write_text("prior report", encoding="utf-8")
        for failure in [
            curl_result(exit_code=77, http_status=0, errormsg="Invalid local CA store"),
            subprocess.CompletedProcess(["curl"], 0, "invalid JSON", ""),
            FileNotFoundError("curl"),
        ]:
            with self.subTest(failure=failure), redirect_stderr(io.StringIO()) as stderr:
                run.reset_mock(side_effect=True)
                run.side_effect = [failure]
                self.assertNotEqual(check_services.main(self.args), 0)
                self.assertIn("curl", stderr.getvalue())
                self.assertEqual(self.output.read_text(encoding="utf-8"), "prior report")

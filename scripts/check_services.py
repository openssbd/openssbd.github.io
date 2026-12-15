#!/usr/bin/env python3
"""Measure HTTP service connectivity and write a JSON observation."""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import yaml


# DNS, connection, timeout, TLS and network I/O errors.
CONNECTIVITY_ERRORS = {5, 6, 7, 28, 35, 51, 52, 55, 56, 60, 64, 83, 90, 91, 97, 98}
# Malformed or incomplete HTTP transfers and redirect loops.
INCOMPLETE_OBSERVATIONS = {8, 16, 18, 47, 61, 92}


def load_services(config_path):
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    services = config.get("services") if isinstance(config, dict) else None
    if not isinstance(services, list) or not services:
        raise ValueError("config must contain a non-empty 'services' list")

    seen_ids = set()
    for index, service in enumerate(services):
        entry = f"services[{index}]"
        if not isinstance(service, dict):
            raise ValueError(f"{entry} must be a mapping")

        for field in ("id", "name", "url"):
            value = service.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{entry}.{field} must be a non-empty string")

        service_id = service["id"]
        if service_id in seen_ids:
            raise ValueError(f"{entry}.id duplicates service ID {service_id!r}")
        seen_ids.add(service_id)

        url = service["url"]
        try:
            parsed = urlsplit(url)
            valid_url = (
                parsed.scheme in ("http", "https")
                and parsed.hostname
                and parsed.port != 0
                and not any(char.isspace() or ord(char) < 32 for char in url)
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            raise ValueError(f"{entry}.url must be an absolute HTTP or HTTPS URL")

        expected_status = service.get("expected_status")
        if type(expected_status) is not int or not 100 <= expected_status <= 599:
            raise ValueError(f"{entry}.expected_status must be an integer from 100 to 599")

        for field in ("connect_timeout", "timeout"):
            value = service.get(field)
            if type(value) not in (int, float):
                raise ValueError(f"{entry}.{field} must be a number of seconds")
            seconds = Decimal(str(value))
            if not seconds.is_finite() or seconds < Decimal("0.001"):
                raise ValueError(f"{entry}.{field} must be finite and at least 0.001 seconds")

    return services


def classify_status(exit_code, http_status, expected_status):
    if exit_code in CONNECTIVITY_ERRORS:
        return "unreachable"
    # curl reports an unsupported redirect protocol after the redirect response.
    if exit_code in INCOMPLETE_OBSERVATIONS or (exit_code == 1 and http_status):
        return "unknown"
    if exit_code != 0:
        raise ValueError(f"unexpected curl exit code {exit_code}")
    if http_status is None:
        return "unknown"
    return "reachable" if http_status == expected_status else "degraded"


def check_service(service):
    result = subprocess.run(
        [
            "curl", "--disable", "--silent", "--show-error", "--globoff",
            "--location", "--proto", "=http,https", "--proto-redir", "=http,https",
            "--connect-timeout", format(Decimal(str(service["connect_timeout"])), "f"),
            "--max-time", format(Decimal(str(service["timeout"])), "f"),
            "--output", os.devnull, "--write-out", "%{json}", "--url", service["url"],
        ],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    exit_code = result.returncode
    try:
        metrics = json.loads(result.stdout)
        http_status = metrics["response_code"] or None
        timing = {
            "dns_lookup_seconds": metrics["time_namelookup"],
            "tcp_connect_seconds": metrics["time_connect"],
            "tls_handshake_seconds": metrics["time_appconnect"],
            "total_seconds": metrics["time_total"],
        }
        remote_ip = metrics["remote_ip"] or None
        error_message = metrics.get("errormsg") or result.stderr.strip() or None
    except (ValueError, KeyError, TypeError) as error:
        detail = result.stderr.strip() or str(error)
        raise ValueError(
            f"{service['id']}: invalid curl measurements (exit {exit_code}): {detail}"
        ) from error

    try:
        status = classify_status(exit_code, http_status, service["expected_status"])
    except ValueError as error:
        detail = f": {error_message}" if error_message else ""
        raise ValueError(f"{service['id']}: {error}{detail}") from error

    return {
        "id": service["id"],
        "name": service["name"],
        "url": service["url"],
        "status": status,
        "http_status": http_status,
        **timing,
        "remote_ip": remote_ip,
        "curl_exit_code": exit_code,
        "curl_error": error_message,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="service definitions in YAML")
    parser.add_argument("--output", required=True, type=Path, help="destination JSON file")
    parser.add_argument("--observer", required=True, help="identifier of the observer")
    args = parser.parse_args(argv)
    if not args.observer.strip():
        parser.error("--observer must be non-empty")

    try:
        services = load_services(args.config)
        observed_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        report = {
            "schema_version": 1,
            "observed_at": observed_at,
            "observer": args.observer,
            "services": [check_service(service) for service in services],
        }
        with TemporaryDirectory(dir=args.output.parent) as directory:
            temporary_output = Path(directory) / args.output.name
            temporary_output.write_text(
                json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
            )
            temporary_output.replace(args.output)
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"check_services: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

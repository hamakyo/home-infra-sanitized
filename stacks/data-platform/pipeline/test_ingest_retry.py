#!/usr/bin/env python3
"""Unit tests for HTTP retry behavior in stacks/data-platform/pipeline/ingest.py."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock


def _load_ingest():
    """Load ingest.py even when optional container-only deps (dlt, psycopg2) are absent."""
    stubbed: list[str] = []
    if "dlt" not in sys.modules:
        try:
            import dlt  # noqa: F401
        except ImportError:
            fake_dlt = types.ModuleType("dlt")

            def _resource(*args, **kwargs):
                def _decorator(fn):
                    return fn
                return _decorator

            fake_dlt.resource = _resource
            sys.modules["dlt"] = fake_dlt
            stubbed.append("dlt")
    if "psycopg2" not in sys.modules:
        try:
            import psycopg2  # noqa: F401
        except ImportError:
            sys.modules["psycopg2"] = types.ModuleType("psycopg2")
            stubbed.append("psycopg2")
    if "requests" not in sys.modules:
        try:
            import requests  # noqa: F401
        except ImportError:
            fake_req = types.ModuleType("requests")

            class RequestException(Exception):
                pass

            class Timeout(RequestException):
                pass

            class ConnectionError(RequestException):
                pass

            class HTTPError(RequestException):
                pass

            exc_mod = types.ModuleType("requests.exceptions")
            exc_mod.RequestException = RequestException
            exc_mod.Timeout = Timeout
            exc_mod.ConnectionError = ConnectionError
            exc_mod.HTTPError = HTTPError
            fake_req.exceptions = exc_mod
            fake_req.Response = object
            fake_req.request = mock.MagicMock()
            sys.modules["requests"] = fake_req
            sys.modules["requests.exceptions"] = exc_mod
            stubbed.append("requests")

    path = Path(__file__).resolve().parent / "ingest.py"
    spec = importlib.util.spec_from_file_location("infra_dwh_ingest", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


ingest = _load_ingest()


class _FakeResponse:
    def __init__(self, status_code: int, payload=None, headers: dict[str, str] | None = None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise ingest.requests.exceptions.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


class TestIngestHttpRetry(unittest.TestCase):
    def test_retries_on_502_and_succeeds(self):
        responses = [
            _FakeResponse(502),
            _FakeResponse(502),
            _FakeResponse(200, {"views": [{"count": 3}]}),
        ]
        sleeps: list[float] = []
        with mock.patch.object(ingest.requests, "request", side_effect=responses) as req_mock, mock.patch.object(
            ingest.time, "sleep", side_effect=sleeps.append
        ):
            out = ingest._github_get_optional("https://api.github.com/repos/infra-admin/demo/traffic/views", headers={})
        self.assertEqual(out, {"views": [{"count": 3}]})
        self.assertEqual(req_mock.call_count, 3)
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_retries_on_connection_error_and_timeout(self):
        side_effects = [
            ingest.requests.exceptions.Timeout("read timed out"),
            ingest.requests.exceptions.ConnectionError("reset by peer"),
            _FakeResponse(200, {"result": "ok"}),
        ]
        sleeps: list[float] = []
        with mock.patch.object(ingest.requests, "request", side_effect=side_effects) as req_mock, mock.patch.object(
            ingest.time, "sleep", side_effect=sleeps.append
        ):
            out = ingest.post_json("https://zabbix.home.example.com/api_jsonrpc.php", {"method": "host.get"}, {})
        self.assertEqual(out, {"result": "ok"})
        self.assertEqual(req_mock.call_count, 3)
        self.assertEqual(sleeps, [1.0, 2.0])

    def test_respects_retry_after_header_with_cap(self):
        responses = [
            _FakeResponse(429, headers={"Retry-After": "5"}),
            _FakeResponse(503, headers={"Retry-After": "120"}),
            _FakeResponse(200, {"ok": True}),
        ]
        sleeps: list[float] = []
        with mock.patch.object(ingest.requests, "request", side_effect=responses), mock.patch.object(
            ingest.time, "sleep", side_effect=sleeps.append
        ):
            out = ingest.get_json("https://api.github.com/user/repos", {})
        self.assertEqual(out, {"ok": True})
        self.assertEqual(sleeps, [5.0, 30.0])

    def test_optional_404_does_not_retry(self):
        sleeps: list[float] = []
        with mock.patch.object(
            ingest.requests, "request", return_value=_FakeResponse(404)
        ) as req_mock, mock.patch.object(ingest.time, "sleep", side_effect=sleeps.append):
            out = ingest._github_get_optional("https://api.github.com/repos/infra-admin/demo/traffic/views", headers={})
        self.assertIsNone(out)
        self.assertEqual(req_mock.call_count, 1)
        self.assertEqual(sleeps, [])

    def test_exhausted_502_raises_http_error(self):
        responses = [_FakeResponse(502), _FakeResponse(502), _FakeResponse(502)]
        sleeps: list[float] = []
        with mock.patch.object(ingest.requests, "request", side_effect=responses) as req_mock, mock.patch.object(
            ingest.time, "sleep", side_effect=sleeps.append
        ):
            with self.assertRaises(ingest.requests.exceptions.HTTPError):
                ingest._github_get_optional("https://api.github.com/repos/infra-admin/demo/traffic/views", headers={})
        self.assertEqual(req_mock.call_count, 3)
        self.assertEqual(sleeps, [1.0, 2.0])



class TestKevAndEpssIngest(unittest.TestCase):
    def test_fetch_cisa_kev_catalog_parses_and_deduplicates(self):
        payload = {
            "catalogVersion": "2026.12.09",
            "vulnerabilities": [
                {
                    "cveID": "cve-2024-3094",
                    "vendorProject": "Tukaani",
                    "product": "XZ Utils",
                    "vulnerabilityName": "XZ Utils Backdoor",
                    "dateAdded": "1999-03-29",
                    "dueDate": "1999-04-19",
                    "knownRansomwareCampaignUse": "Unknown",
                },
                {
                    "cveID": "CVE-2024-3094",
                    "vendorProject": "Duplicate",
                },
                {
                    "cveID": "NOT-A-CVE",
                    "vendorProject": "Invalid",
                },
                {
                    "cveID": "",
                },
            ],
        }
        with mock.patch.object(
            ingest.requests, "request", return_value=_FakeResponse(200, payload)
        ) as req_mock:
            rows = ingest.fetch_cisa_kev_catalog("https://example.test/kev.json")
        self.assertEqual(req_mock.call_count, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["cve_id"], "CVE-2024-3094")
        self.assertEqual(rows[0]["vendor_project"], "Tukaani")
        self.assertEqual(rows[0]["product"], "XZ Utils")
        self.assertEqual(rows[0]["date_added"], "1999-03-29")
        self.assertEqual(rows[0]["due_date"], "1999-04-19")
        self.assertEqual(rows[0]["known_ransomware_campaign_use"], "Unknown")
        self.assertEqual(rows[0]["catalog_version"], "2026.12.09")

    def test_fetch_cisa_kev_catalog_handles_transient_error(self):
        with mock.patch.object(
            ingest.requests,
            "request",
            side_effect=[_FakeResponse(503), _FakeResponse(503), _FakeResponse(503)],
        ), mock.patch.object(ingest.time, "sleep"):
            rows = ingest.fetch_cisa_kev_catalog("https://example.test/kev.json")
        self.assertEqual(rows, [])

    def test_fetch_epss_scores_empty_makes_no_http_call(self):
        with mock.patch.object(ingest.requests, "request") as req_mock:
            rows = ingest.fetch_epss_scores(["", None, "GHSA-1234-5678"])
        self.assertEqual(rows, [])
        self.assertEqual(req_mock.call_count, 0)

    def test_fetch_epss_scores_batches_100_and_parses_floats(self):
        cves = [f"CVE-2025-{10000 + i}" for i in range(205)]
        cves.append("cve-2025-10000")  # duplicate lowercase
        cves.append("GHSA-xxxx-yyyy")  # non-CVE ignored

        batch_sizes: list[int] = []

        def fake_request(method, url, headers=None, params=None, json=None, timeout=None):
            requested = [c for c in (params or {}).get("cve", "").split(",") if c]
            batch_sizes.append(len(requested))
            return _FakeResponse(
                200,
                {
                    "status": "OK",
                    "data": [
                        {
                            "cve": c,
                            "epss": "0.425000000",
                            "percentile": "0.972100000",
                            "date": "1999-12-09",
                        }
                        for c in requested
                    ],
                },
            )

        with mock.patch.object(ingest.requests, "request", side_effect=fake_request):
            rows = ingest.fetch_epss_scores(cves, "https://example.test/epss", batch_size=100)
        self.assertEqual(batch_sizes, [100, 100, 5])
        self.assertEqual(len(rows), 205)
        self.assertAlmostEqual(rows[0]["epss_probability"], 0.425)
        self.assertAlmostEqual(rows[0]["epss_percentile"], 0.9721)
        self.assertEqual(rows[0]["model_date"], "1999-12-09")
        self.assertEqual(rows[0]["snapshot_date"], ingest.SNAPSHOT_DATE)

    def test_fetch_epss_scores_skips_failed_batch_and_keeps_others(self):
        cves = [f"CVE-2025-{20000 + i}" for i in range(5)]
        responses = [
            _FakeResponse(502),
            _FakeResponse(502),
            _FakeResponse(502),
            _FakeResponse(
                200,
                {
                    "status": "OK",
                    "data": [
                        {"cve": "CVE-2025-20002", "epss": "0.15", "percentile": "0.80", "date": "1999-12-09"},
                        {"cve": "CVE-2025-20003", "epss": "0.25", "percentile": "0.95", "date": "1999-12-09"},
                    ],
                },
            ),
            _FakeResponse(
                200,
                {
                    "status": "OK",
                    "data": [
                        {"cve": "CVE-2025-20004", "epss": "0.01", "percentile": "0.30", "date": "1999-12-09"},
                    ],
                },
            ),
        ]
        with mock.patch.object(ingest.requests, "request", side_effect=responses), mock.patch.object(
            ingest.time, "sleep"
        ):
            rows = ingest.fetch_epss_scores(cves, "https://example.test/epss", batch_size=2)
        self.assertEqual([r["cve"] for r in rows], ["CVE-2025-20002", "CVE-2025-20003", "CVE-2025-20004"])

    def test_collect_observed_cves_merges_fleet_and_dependabot(self):
        fleet_rows = [{"cve": "CVE-2024-0001"}, {"cve": "cve-2024-0002"}, {"cve": ""}]
        gh_bundle = {
            "dependabot_alerts": [
                {"cve_id": "CVE-2024-0002"},
                {"cve_id": "CVE-2025-9999"},
                {"cve_id": ""},
            ]
        }
        with mock.patch.object(ingest, "_load_fleet_vulnerabilities", return_value=fleet_rows), mock.patch.object(
            ingest, "_load_github_bundle", return_value=gh_bundle
        ):
            out = ingest._collect_observed_cves()
        self.assertEqual(out, ["CVE-2024-0001", "CVE-2024-0002", "CVE-2025-9999"])

if __name__ == "__main__":
    unittest.main()

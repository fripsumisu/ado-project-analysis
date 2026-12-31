import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import ado_pipeline_reporter
import agent_concurrency as concurrency


def instant(value):
    return concurrency.parse_instant(value)


def job(start, end, name="job", pool=1):
    return concurrency.Job("project-id", "Project", "1", "Pipeline", "1", name, name,
                           1, "agent", pool, f"pool-{pool}", instant(start), instant(end))


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.start = instant("2026-01-01T00:00:00Z")
        self.end = instant("2026-01-01T00:00:10Z")

    def metric(self, jobs):
        return concurrency.calculate_metrics(jobs, self.start, self.end)

    def test_no_jobs(self):
        result = self.metric([])
        self.assertEqual((result["peak"], result["average"], result["p95"]), (0, 0, 0))
        self.assertEqual(result["periods"], [(self.start, self.end)])
        self.assertEqual(result["peak_jobs"], [])

    def test_single_job_and_weighted_p95(self):
        result = self.metric([job("2026-01-01T00:00:01Z", "2026-01-01T00:00:05Z")])
        self.assertEqual(result["peak"], 1)
        self.assertEqual(result["first"], instant("2026-01-01T00:00:01Z"))
        self.assertEqual(result["average"], Decimal("0.4"))
        self.assertEqual(result["p95"], 1)
        self.assertEqual(result["hours"], Decimal(4) / Decimal(3600))

    def test_disjoint_peak_periods_and_finish_before_start(self):
        first = job("2026-01-01T00:00:01Z", "2026-01-01T00:00:03Z", "one")
        second = job("2026-01-01T00:00:03Z", "2026-01-01T00:00:04Z", "two")
        third = job("2026-01-01T00:00:07Z", "2026-01-01T00:00:08Z", "three")
        result = self.metric([first, second, third])
        self.assertEqual(result["peak"], 1)
        self.assertEqual(result["peak_duration"], 4)
        self.assertEqual(result["peak_jobs"], [first])
        self.assertEqual(result["periods"], [
            (instant("2026-01-01T00:00:01Z"), instant("2026-01-01T00:00:04Z")),
            (instant("2026-01-01T00:00:07Z"), instant("2026-01-01T00:00:08Z")),
        ])

    def test_overlapping_identical_starts_and_pools(self):
        jobs = [
            job("2026-01-01T00:00:01Z", "2026-01-01T00:00:04Z", "one"),
            job("2026-01-01T00:00:01Z", "2026-01-01T00:00:06Z", "two", 2),
            job("2026-01-01T00:00:03Z", "2026-01-01T00:00:05Z", "three"),
        ]
        result = self.metric(jobs)
        self.assertEqual((result["peak"], result["first"]), (3, instant("2026-01-01T00:00:03Z")))
        self.assertEqual(result["peak_jobs"], jobs)
        self.assertEqual(result["average"], Decimal(1))
        report = concurrency.Report("org", self.start, self.end, self.end, jobs=jobs)
        summary, pools, _ = concurrency.report_values(report)
        self.assertEqual(dict(summary)["Self-Hosted-Pools"], 2)
        self.assertEqual([(row[0], row[2], row[3]) for row in pools], [(1, 2, 2), (2, 1, 1)])

    def test_percentile_weights_elapsed_time_not_events(self):
        jobs = [job("2026-01-01T00:00:09.9Z", "2026-01-01T00:00:09.99Z")]
        self.assertEqual(self.metric(jobs)["p95"], 0)

    def test_submicrosecond_order_is_preserved(self):
        jobs = [job("2026-01-01T00:00:00.0000001Z", "2026-01-01T00:00:00.0000002Z")]
        result = self.metric(jobs)
        self.assertEqual(result["peak_duration"], Decimal("0.0000001"))
        self.assertEqual(result["first"].isoformat(), "2026-01-01T00:00:00.0000001Z")


class PeriodTest(unittest.TestCase):
    def test_month_end_and_leap_year(self):
        for end, expected in [
            ("2026-12-30T15:22:05.1234567Z", "2026-09-30T15:22:05.1234567Z"),
            ("2024-05-31T12:00:00Z", "2024-02-29T12:00:00Z"),
            ("2025-05-31T12:00:00Z", "2025-02-28T12:00:00Z"),
        ]:
            with self.subTest(end=end):
                self.assertEqual(concurrency.subtract_months(instant(end), 3).isoformat(), expected)

    def test_dates_and_timezone_offsets(self):
        self.assertEqual(instant("2026-01-01").isoformat(), "2026-01-01T00:00:00Z")
        self.assertEqual(instant("2026-01-01T00:00:00.0000000Z").isoformat(), "2026-01-01T00:00:00Z")
        self.assertEqual(instant("2026-01-01T01:00:00.1234567+01:00").isoformat(),
                         "2026-01-01T00:00:00.1234567Z")
        for value in ("2026-02-30", "2026-01-01T12:00:00", "nonsense"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                instant(value)


class FakeClient:
    org_url = "https://dev.azure.com/org"

    def __init__(self):
        self.projects = [{"id": "p1", "name": "First"}, {"id": "p2", "name": "Second"}]
        self.builds = {
            "p1": [{"id": 1, "definition": {"id": 7, "name": "Build"}}],
            "p2": [{"id": 2, "definition": {"id": 8, "name": "Build 2"}}],
        }
        self.timelines = {}
        self.pools = {
            1: {"id": 1, "name": "on-prem", "isHosted": False},
            2: {"id": 2, "name": "hosted", "isHosted": True},
            3: {"id": 3, "name": "other", "isHosted": False},
        }
        self.calls = []

    def list(self, url, **params):
        self.calls.append((url, params))
        if url.endswith("/_apis/projects"):
            return self.projects
        project = url.split("/")[-4]
        value = self.builds[project]
        if isinstance(value, Exception):
            raise value
        return value

    def get(self, url):
        self.calls.append((url, {}))
        value = self.timelines[url.split("/builds/")[1]]
        if isinstance(value, Exception):
            raise value
        return {"records": value}, {}

    def pool_for_queue(self, project_url, queue_id):
        if queue_id == 99:
            raise ValueError("queue not found")
        return self.pools[queue_id]


def record(identifier="job", **overrides):
    value = {
        "id": identifier, "type": "Job", "attempt": 1, "workerName": "agent",
        "queueId": 1, "state": "completed", "startTime": "2025-12-31T23:59:58Z",
        "finishTime": "2026-01-01T00:00:05Z",
    }
    value.update(overrides)
    return value


class CollectionTest(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.start = instant("2026-01-01T00:00:00Z")
        self.end = instant("2026-01-01T00:00:10Z")
        self.snapshot = instant("2026-01-01T00:00:20Z")
        self.client.timelines = {"1/timeline": [], "2/timeline": []}

    def collect(self):
        return concurrency.collect_report(self.client, "org", self.start, self.end, self.snapshot)

    def test_no_builds(self):
        self.client.builds = {"p1": [], "p2": []}
        report = self.collect()
        self.assertEqual((report.projects, report.builds, report.jobs), (2, 0, []))
        self.assertEqual(dict(concurrency.report_values(report)[0])["Completeness"], "Unverified")
        build_calls = [params for url, params in self.client.calls if url.endswith("/_apis/build/builds")]
        self.assertTrue(all("minTime" not in params for params in build_calls))
        self.assertTrue(all(params["queryOrder"] == "queueTimeDescending" for params in build_calls))
        self.assertTrue(all(params["deletedFilter"] == "includeDeleted" for params in build_calls))

    def test_multiple_projects_jobs_pools_and_clipping(self):
        self.client.timelines["1/timeline"] = [
            record("a"), record("b", startTime="2026-01-01T00:00:02Z",
                                finishTime="2026-01-01T00:00:12Z", queueId=3),
            record("hosted", queueId=2),
            record("skip", result="skipped"),
        ]
        self.client.timelines["2/timeline"] = [record("c")]
        report = self.collect()
        self.assertEqual((report.projects, report.builds, len(report.jobs)), (2, 2, 3))
        self.assertEqual(report.jobs[0].start, self.start)
        self.assertEqual(report.jobs[1].end, self.end)
        self.assertEqual(concurrency.report_values(report)[2]["peak"], 3)

    def test_running_and_incomplete_unresolved_agentless(self):
        self.client.timelines["1/timeline"] = [
            record("running", state="inProgress", finishTime=None),
            record("missing-finish", finishTime=None),
            record("missing-start", startTime=None),
            record("bad-time", startTime="invalid"),
            record("unknown-queue", queueId=99),
            record("no-queue", queueId=None),
            record("server", workerName=None, queueId=None),
        ]
        report = self.collect()
        self.assertEqual(len(report.jobs), 1)
        self.assertEqual(report.jobs[0].end, self.end)
        self.assertEqual((report.incomplete, report.unresolved), (3, 3))
        self.assertEqual(dict(concurrency.report_values(report)[0])["Completeness"], "Partial")

    def test_future_end_running_is_clipped_to_snapshot_and_flagged(self):
        self.snapshot = instant("2026-01-01T00:00:03Z")
        self.client.timelines["1/timeline"] = [record("running", state="inProgress", finishTime=None)]
        report = self.collect()
        self.assertEqual(report.jobs[0].end, self.snapshot)
        self.assertEqual(report.incomplete, 1)

    def test_previous_attempts_and_duplicate_records(self):
        first = record("first", attempt=1)
        second = record("second", attempt=2, previousAttempts=[
            {"timelineId": "old", "recordId": "first", "attempt": 1},
        ])
        self.client.timelines["1/timeline"] = [second, second]
        self.client.timelines["1/timeline/old"] = [first, first]
        report = self.collect()
        self.assertEqual([job.attempt for job in report.jobs], [2, 1])
        self.assertEqual(report.incomplete, 0)

    def test_failed_project_and_timeline_are_partial(self):
        self.client.builds["p2"] = requests.HTTPError("403 Forbidden")
        self.client.timelines["1/timeline"] = requests.HTTPError("404 Not Found")
        report = self.collect()
        self.assertEqual((report.projects, report.builds), (1, 1))
        self.assertEqual(len(report.issues), 2)
        self.assertEqual(dict(concurrency.report_values(report)[0])["Completeness"], "Partial")

    def test_missing_previous_attempt_is_incomplete(self):
        self.client.timelines["1/timeline"] = [record(previousAttempts=[
            {"timelineId": "old", "recordId": "missing", "attempt": 1},
        ])]
        self.client.timelines["1/timeline/old"] = []
        self.assertEqual(self.collect().incomplete, 1)

    def test_deleted_build_and_missing_pipeline_id_are_reported(self):
        self.client.builds["p1"][0] = {"id": 1, "deleted": True}
        self.client.timelines["1/timeline"] = [record()]
        report = self.collect()
        self.assertEqual(len(report.jobs), 1)
        self.assertEqual(len(report.issues), 2)
        self.assertEqual(dict(concurrency.report_values(report)[0])["Completeness"], "Partial")

    def test_unauthorized_project_aborts(self):
        response = requests.Response()
        response.status_code = 401
        self.client.builds["p1"] = requests.HTTPError("401", response=response)
        with self.assertRaises(requests.HTTPError):
            self.collect()


class ApiAndCliTest(unittest.TestCase):
    @patch("agent_concurrency.requests.Session")
    def test_pagination_pool_queue_and_retry_configuration(self, session_class):
        session = session_class.return_value
        response1, response2, queue, pool = [Mock() for _ in range(4)]
        response1.json.return_value = {"value": [{"id": 1}]}
        response1.headers = {"x-ms-continuationtoken": "next"}
        response2.json.return_value = {"value": [{"id": 2}]}
        response2.headers = {}
        queue.json.return_value = {"id": 10, "pool": {"id": 20}}
        queue.headers = {}
        pool.json.return_value = {"id": 20, "name": "Pool", "isHosted": False}
        pool.headers = {}
        session.get.side_effect = [response1, response2, queue, pool]
        client = concurrency.Client("org", "secret", ado_pipeline_reporter.get_api_items)
        self.assertEqual(len(client.list("https://example.test/items")), 2)
        self.assertEqual(session.get.call_args_list[1].kwargs["params"]["continuationToken"], "next")
        self.assertEqual(client.pool_for_queue("https://example.test/project", 10)["id"], 20)
        self.assertEqual(client.pool_for_queue("https://example.test/project", 10)["id"], 20)
        self.assertEqual(session.get.call_count, 4)
        retry = session.mount.call_args.args[1].max_retries
        self.assertIn(429, retry.status_forcelist)
        self.assertTrue(retry.respect_retry_after_header)
        self.assertEqual(session.get.call_args.kwargs["timeout"], 30)

    @patch("agent_concurrency.requests.Session")
    def test_end_to_end_with_mocked_service(self, session_class):
        session = session_class.return_value

        def response(url, headers, params, timeout):
            self.assertEqual(timeout, 30)
            self.assertEqual(params["api-version"], "7.1")
            result = Mock()
            result.headers = {}
            if url.endswith("/_apis/projects"):
                body = {"value": [{"id": "p1", "name": "First"}]}
            elif url.endswith("/_apis/build/builds"):
                body = {"value": [{"id": 1, "definition": {"id": 7, "name": "Pipeline"}}]}
            elif url.endswith("/timeline"):
                body = {"records": [record("first"), record("second")]}
            elif url.endswith("/queues/1"):
                body = {"id": 1, "pool": {"id": 11}}
            elif url.endswith("/pools/11"):
                body = {"id": 11, "name": "Self-hosted", "isHosted": False}
            else:
                self.fail(f"Unexpected URL: {url}")
            result.json.return_value = body
            return result

        session.get.side_effect = response
        output = io.StringIO()
        resources = Path(__file__).parent / "resources"
        with tempfile.TemporaryDirectory(dir=resources) as directory:
            output_directory = Path(directory) / "output"
            with patch("agent_concurrency.OUTPUT_DIRECTORY", output_directory), redirect_stdout(output):
                result = ado_pipeline_reporter.main([
                    "agent-concurrency", "-o", "org", "-t", "very-secret",
                    "--from", "2026-01-01", "--to", "2026-01-02",
                ])
            for name in ("concurrency.csv", "concurrency-pools.csv", "concurrency-peak-periods.csv",
                         "concurrency-peak-jobs.csv", "concurrency-issues.csv"):
                self.assertTrue((output_directory / name).is_file())
        self.assertEqual(result, 0)
        self.assertIn("Observed-Maximum-Concurrency: 2", output.getvalue())
        self.assertIn("Self-hosted (ID 11): peak=2", output.getvalue())
        self.assertNotIn("very-secret", output.getvalue())

    @patch("agent_concurrency.requests.Session")
    def test_repeated_continuation_token_fails(self, session_class):
        response = Mock()
        response.json.return_value = {"value": []}
        response.headers = {"x-ms-continuationtoken": "same"}
        session_class.return_value.get.return_value = response
        client = concurrency.Client("org", "token", ado_pipeline_reporter.get_api_items)
        with self.assertRaisesRegex(ValueError, "Repeated continuation token"):
            client.list("https://example.test/items")

    def test_cli_invalid_ranges_and_existing_dispatch(self):
        with self.assertLogs("agent_concurrency", level="ERROR"):
            self.assertEqual(ado_pipeline_reporter.main([
                "agent-concurrency", "-o", "org", "-t", "token",
                "--from", "2026-01-02", "--to", "2026-01-01",
            ]), 1)
        with patch("agent_concurrency.collect_report") as collect, patch("agent_concurrency.Client"):
            now = instant("2026-12-30T12:00:00.123456Z")
            collect.return_value = concurrency.Report("org", concurrency.subtract_months(now, 3), now, now)
            with patch("agent_concurrency.instant_from_datetime", return_value=now), \
                    patch("agent_concurrency.display_and_export") as display, redirect_stdout(io.StringIO()):
                self.assertEqual(ado_pipeline_reporter.main([
                    "agent-concurrency", "-o", "org", "-t", "token",
                    "--output", "custom.csv",
                ]), 0)
            self.assertEqual(collect.call_args.args[2].isoformat(), "2026-09-30T12:00:00.123456Z")
            self.assertEqual(display.call_args.args[1], "custom.csv")
            with patch("agent_concurrency.display_and_export") as display:
                self.assertEqual(ado_pipeline_reporter.main([
                    "agent-concurrency", "-o", "org", "-t", "token",
                ]), 0)
            self.assertEqual(display.call_args.args[1],
                             Path(__file__).resolve().parents[2] / "output" / "concurrency.csv")

    def test_csv_export_has_summary_pools_periods_jobs_and_issues(self):
        start, end = instant("2026-01-01T00:00:00Z"), instant("2026-01-01T00:00:10Z")
        report = concurrency.Report("org", start, end, end, jobs=[
            job("2026-01-01T00:00:01Z", "2026-01-01T00:00:02Z")
        ], issues=["an issue"])
        resources = Path(__file__).parent / "resources"
        with tempfile.TemporaryDirectory(dir=resources) as directory:
            output = Path(directory) / "report.csv"
            with redirect_stdout(io.StringIO()):
                concurrency.display_and_export(report, output)
            for name in ("report.csv", "report-pools.csv", "report-peak-periods.csv",
                         "report-peak-jobs.csv", "report-issues.csv"):
                self.assertTrue((Path(directory) / name).is_file())
            with output.open(newline="", encoding="utf-8") as file:
                self.assertEqual(dict(list(csv.reader(file))[1:])["Completeness"], "Partial")
            with (Path(directory) / "report-peak-jobs.csv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(rows[0]["Start-UTC"], "2026-01-01T00:00:01Z")


if __name__ == "__main__":
    unittest.main()

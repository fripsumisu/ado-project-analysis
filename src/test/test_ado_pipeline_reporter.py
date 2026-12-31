import base64
import csv
import runpy
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import ado_pipeline_reporter as reporter
import ado_repo_branch_manager as branch_manager
import project_summary_to_csv as project_summary
from ado_repo_branch_manager import write_csv_branch_summary


EXPECTED_COLUMNS = [
    "Project-Name", "Pipeline-ID", "Pipeline-Name", "Pipeline-Status",
    "Pipeline-Type", "Pipeline-Created", "Agent-Pool",
    "Date-Time-Last-Built", "Last-Build-Status",
]


def api_response(values, continuation_token=None):
    response = Mock()
    response.json.return_value = {"value": values}
    response.headers = {}
    if continuation_token:
        response.headers["x-ms-continuationtoken"] = continuation_token
    return response


class PipelineReporterTest(unittest.TestCase):
    def setUp(self):
        self.definition = {
            "project": {"name": "My Project"},
            "id": 42,
            "name": 'Build, "release"\nproduction',
            "queueStatus": "enabled",
            "type": "build",
            "createdDate": "2026-10-01T08:09:10.123Z",
            "queue": {"name": "Azure Pipelines"},
        }
        self.build = {
            "startTime": "2026-12-30T11:12:13.1234567Z",
            "status": "completed",
            "result": "failed",
        }
        resources_directory = Path(__file__).resolve().parent / "resources"
        self.temp_directory = tempfile.TemporaryDirectory(dir=resources_directory)
        self.addCleanup(self.temp_directory.cleanup)
        self.output_directory = Path(self.temp_directory.name) / "output"
        output_patch = patch.object(reporter, "OUTPUT_DIRECTORY", self.output_directory)
        output_patch.start()
        self.addCleanup(output_patch.stop)

    def read_report(self, path):
        with path.open(newline="", encoding="utf-8") as csvfile:
            return list(csv.reader(csvfile))

    def test_mapping_and_column_order(self):
        self.assertEqual(reporter.CSV_COLUMNS, EXPECTED_COLUMNS)
        self.assertEqual(reporter.get_pipeline_row(self.definition, self.build), [
            "My Project", 42, 'Build, "release"\nproduction', "enabled",
            "build", "2026-10-01", "Azure Pipelines",
            "2026-12-30T11:12:13", "completed",
        ])

    def test_missing_and_null_properties(self):
        self.assertEqual(reporter.get_pipeline_row({}, {}), [""] * 9)
        definition = {key: None for key in self.definition}
        build = {"startTime": None, "status": None}
        self.assertEqual(reporter.get_pipeline_row(definition, build), [""] * 9)
        self.assertEqual(reporter.get_pipeline_row({"project": {}, "queue": {}}, {}),
                         [""] * 9)
        self.assertEqual(reporter.get_pipeline_row({
            "project": {"name": None}, "queue": {"name": None},
        }, {}), [""] * 9)

    def test_dates_without_fractional_seconds(self):
        for timestamp in ("2026-12-30T11:12:13Z", "2026-12-30T11:12:13+01:00"):
            with self.subTest(timestamp=timestamp):
                row = reporter.get_pipeline_row(
                    {"createdDate": "2026-10-01"}, {"startTime": timestamp})
                self.assertEqual(row[5], "2026-10-01")
                self.assertEqual(row[7], "2026-12-30T11:12:13")

    @patch.object(reporter.requests, "get")
    def test_single_project_csv_and_api_queries(self, get):
        get.side_effect = [api_response([self.definition]), api_response([self.build])]
        with self.assertLogs(reporter.logger, level="INFO") as logs:
            path = reporter.write_pipeline_report("my-org", "test-pat", "My Project")
        self.assertEqual(path.name, f"my-org+My Project+pipelines+{date.today()}+.csv")
        rows = self.read_report(path)
        self.assertEqual(rows[0], EXPECTED_COLUMNS)
        self.assertEqual(rows[1], [str(value) for value in
                                  reporter.get_pipeline_row(self.definition, self.build)])
        self.assertEqual(len(rows), 2)
        raw_csv = path.read_text(encoding="utf-8")
        self.assertIn('"Build, ""release""\nproduction"', raw_csv)
        calls = get.call_args_list
        self.assertEqual(calls[0].kwargs["url"],
                         "https://dev.azure.com/my-org/My%20Project/_apis/build/definitions")
        self.assertEqual(calls[0].kwargs["params"],
                         {"api-version": "7.1", "includeAllProperties": "true"})
        self.assertEqual(calls[1].kwargs["url"],
                         "https://dev.azure.com/my-org/My%20Project/_apis/build/builds")
        self.assertEqual(calls[1].kwargs["params"], {
            "api-version": "7.1", "definitions": 42,
            "queryOrder": "startTimeDescending", "$top": 1,
        })
        expected_token = base64.b64encode(b":test-pat").decode("ascii")
        self.assertEqual(calls[0].kwargs["headers"]["Authorization"],
                         f"Basic {expected_token}")
        self.assertEqual(calls[1].kwargs["timeout"], 30)
        messages = "\n".join(logs.output)
        self.assertIn("Getting pipelines for project My Project", messages)
        self.assertIn("Getting last build datetime for pipeline Build,", messages)
        self.assertNotIn("test-pat", messages)

    @patch.object(reporter.requests, "get")
    def test_all_projects_and_definitions_are_paginated(self, get):
        second_definition = {**self.definition, "id": 43, "name": "Another pipeline"}
        third_definition = {
            **self.definition, "id": 44, "project": {"name": "Second Project"},
        }
        get.side_effect = [
            api_response([{"name": "My Project"}], "project-page-2"),
            api_response([{"name": "Second Project"}]),
            api_response([self.definition], "definition-page-2"),
            api_response([second_definition]),
            api_response([self.build]),
            api_response([]),
            api_response([third_definition]),
            api_response([self.build]),
        ]
        with self.assertLogs(reporter.logger, level="INFO") as logs:
            path = reporter.write_pipeline_report("my-org", "test-pat")
        self.assertEqual(path.name, f"my-org+pipelines+{date.today()}+.csv")
        rows = self.read_report(path)
        self.assertEqual(len(rows), 4)
        self.assertEqual([row[1] for row in rows[1:]], ["42", "43", "44"])
        self.assertEqual(rows[2][-2:], ["", ""])
        self.assertEqual(rows[3][0], "Second Project")
        calls = get.call_args_list
        self.assertEqual(calls[0].kwargs["url"],
                         "https://dev.azure.com/my-org/_apis/projects")
        self.assertEqual(calls[1].kwargs["params"]["continuationToken"], "project-page-2")
        self.assertEqual(calls[3].kwargs["params"]["continuationToken"], "definition-page-2")
        self.assertNotIn("continuationToken", calls[6].kwargs["params"])
        messages = "\n".join(logs.output)
        self.assertIn("Getting all projects in organisation my-org", messages)
        self.assertIn("Found 2 projects in organisation my-org", messages)
        self.assertIn("Getting pipelines for project Second Project", messages)

    @patch.object(reporter.requests, "get")
    def test_no_projects_writes_header_only(self, get):
        get.return_value = api_response([])
        path = reporter.write_pipeline_report("my-org", "test-pat")
        self.assertEqual(self.read_report(path), [EXPECTED_COLUMNS])
        self.assertEqual(get.call_count, 1)

    @patch.object(reporter.requests, "get")
    def test_no_pipelines_writes_header_only(self, get):
        get.return_value = api_response([])
        path = reporter.write_pipeline_report("my-org", "test-pat", "My Project")
        self.assertEqual(self.read_report(path), [EXPECTED_COLUMNS])
        self.assertEqual(get.call_count, 1)

    @patch.object(reporter.requests, "get")
    def test_http_failure_does_not_write_report(self, get):
        response = api_response([])
        response.raise_for_status.side_effect = requests.HTTPError("403 Forbidden")
        get.return_value = response
        with self.assertRaises(requests.HTTPError):
            reporter.write_pipeline_report("my-org", "test-pat", "My Project")
        self.assertFalse(self.output_directory.exists())

    @patch.object(reporter.requests, "get")
    def test_invalid_api_body_is_not_an_empty_report(self, get):
        for body in ({}, {"value": None}, {"value": ["not an object"]}, []):
            with self.subTest(body=body):
                response = api_response([])
                response.json.return_value = body
                get.return_value = response
                with self.assertRaises(ValueError):
                    reporter.write_pipeline_report("my-org", "test-pat", "My Project")
        self.assertFalse(self.output_directory.exists())

    @patch.object(reporter.requests, "get")
    def test_repeated_continuation_token_fails(self, get):
        get.side_effect = [api_response([], "same"), api_response([], "same")]
        with self.assertRaisesRegex(ValueError, "Repeated continuation token"):
            reporter.get_api_items("https://dev.azure.com/my-org/_apis/projects", {})

    @patch.object(reporter.requests, "get")
    def test_missing_pipeline_id_fails_before_build_query(self, get):
        get.return_value = api_response([{"name": "Missing ID"}])
        with self.assertRaisesRegex(ValueError, "missing its ID"):
            reporter.write_pipeline_report("my-org", "test-pat", "My Project")
        self.assertEqual(get.call_count, 1)
        self.assertFalse(self.output_directory.exists())

    @patch.object(reporter, "write_pipeline_report")
    def test_cli_arguments(self, write_report):
        self.assertEqual(reporter.main(["-o", "my-org", "-t", "test-pat",
                                       "-pj", "My Project"]), 0)
        write_report.assert_called_once_with("my-org", "test-pat", "My Project")
        write_report.reset_mock()
        self.assertEqual(reporter.main(["--organisation", "my-org",
                                       "--token", "test-pat"]), 0)
        write_report.assert_called_once_with("my-org", "test-pat", None)

    @patch.object(reporter, "write_pipeline_report")
    def test_cli_failure_is_logged_and_returns_nonzero(self, write_report):
        write_report.side_effect = requests.HTTPError("403 Forbidden")
        with self.assertLogs(reporter.logger, level="ERROR") as logs:
            self.assertEqual(reporter.main(["-o", "my-org", "-t", "test-pat"]), 1)
        self.assertIn("403 Forbidden", "\n".join(logs.output))

    def test_shared_writer_preserves_branch_report(self):
        write_csv_branch_summary(self.temp_directory.name, "my-repo", {
            "value": [{
                "name": "refs/heads/feature/example", "objectId": "abc123",
                "creator": {"displayName": 'Example, "User"'},
            }],
        })
        self.assertEqual(self.read_report(Path(self.temp_directory.name) / "my-repo.branches.csv"), [
            ["Branch_Name", "Branch_Id", "Branch_Creator"],
            ["feature/example", "abc123", 'Example, "User"'],
        ])


class CsvOutputPathsTest(unittest.TestCase):
    @patch.object(reporter, "write_csv_rows")
    @patch.object(reporter.requests, "get")
    def test_pipeline_invocation_writes_to_repository_output(self, get, write_rows):
        get.return_value = api_response([])
        self.assertEqual(reporter.main(["-o", "my-org", "-t", "test-pat",
                                       "-pj", "My Project"]), 0)
        output_path = write_rows.call_args.args[0]
        repository_root = Path(__file__).resolve().parents[2]
        self.assertEqual(output_path.parent, repository_root / "output")

    @patch.object(branch_manager, "write_csv_branch_summary")
    @patch.object(branch_manager, "get_branch_summary")
    @patch.object(branch_manager, "get_repo_id", return_value="repo-id")
    def test_branch_invocation_writes_to_repository_output(self, get_id, get_summary, write_summary):
        get_summary.return_value = {"value": []}
        with patch.object(sys, "argv", [
            "ado_repo_branch_reporter", "-opt", "list", "-r", "my-repo",
            "-pj", "My Project", "-o", "my-org", "-tk", "test-pat",
        ]):
            runpy.run_module("ado_repo_branch_reporter", run_name="__main__")
        repository_root = Path(__file__).resolve().parents[2]
        write_summary.assert_called_once_with(
            directory=str(repository_root / "output"),
            repo_name="my-repo", ado_branch_summary={"value": []},
        )

    @patch.object(project_summary, "write_csv_rows")
    def test_project_summary_writes_to_repository_output(self, write_rows):
        project_summary.write_csv_summary({
            "projectRepos": [{"name": "empty-repo", "size": 0, "cloneUrl": "https://example.com"}],
        })
        output_path, headers, rows = write_rows.call_args.args
        repository_root = Path(__file__).resolve().parents[2]
        self.assertEqual(output_path, repository_root / "output" / "digital-customer-data.csv")
        self.assertEqual(headers[0], "Repo_Name")
        self.assertEqual(list(rows), [["empty-repo", 0, "https://example.com"]])


if __name__ == "__main__":
    unittest.main()

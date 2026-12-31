import base64
import logging
from argparse import ArgumentDefaultsHelpFormatter, ArgumentParser
from datetime import date
from pathlib import Path
from urllib.parse import quote

import requests

from csv_utils import OUTPUT_DIRECTORY, write_csv_rows
from requests_utils import get_request_headers


logger = logging.getLogger(__name__)
CSV_COLUMNS = [
    "Project-Name",
    "Pipeline-ID",
    "Pipeline-Name",
    "Pipeline-Status",
    "Pipeline-Type",
    "Pipeline-Created",
    "Agent-Pool",
    "Date-Time-Last-Built",
    "Last-Build-Status",
]


def get_nested_value(source: dict, property_path: str):
    value = source
    for key in property_path.split("."):
        if not isinstance(value, dict):
            return ""
        value = value.get(key)
    return "" if value is None else value


def get_pipeline_row(definition: dict, build: dict) -> list:
    created_date = get_nested_value(definition, "createdDate")
    start_time = get_nested_value(build, "startTime")
    return [
        get_nested_value(definition, "project.name"),
        get_nested_value(definition, "id"),
        get_nested_value(definition, "name"),
        get_nested_value(definition, "queueStatus"),
        get_nested_value(definition, "type"),
        created_date.split("T", 1)[0],
        get_nested_value(definition, "queue.name"),
        start_time[:19],
        get_nested_value(build, "status"),
    ]


def get_api_page(url: str, headers: dict, params: dict) -> tuple[list[dict], str | None]:
    response = requests.get(url=url, headers=headers, params=params, timeout=30)
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict) or not isinstance(body.get("value"), list):
        raise ValueError(f"Invalid list response from {url}")
    values = body["value"]
    if not all(isinstance(value, dict) for value in values):
        raise ValueError(f"Invalid list entries from {url}")
    return values, response.headers.get("x-ms-continuationtoken")


def get_api_items(url: str, headers: dict, _get_page=None, **params) -> list[dict]:
    query = {"api-version": "7.1", **params}
    items = []
    seen_tokens = set()
    while True:
        page, continuation_token = (_get_page or get_api_page)(url, headers, query)
        items.extend(page)
        if not continuation_token:
            return items
        if continuation_token in seen_tokens:
            raise ValueError(f"Repeated continuation token from {url}")
        seen_tokens.add(continuation_token)
        query["continuationToken"] = continuation_token


def get_latest_build(project_url: str, headers: dict, definition: dict) -> dict:
    pipeline_id = definition.get("id")
    if pipeline_id is None:
        raise ValueError("Pipeline definition is missing its ID")
    url = f"{project_url}/_apis/build/builds"
    logger.info("Getting last build datetime for pipeline %s (ID %s): %s",
                definition.get("name", ""), pipeline_id, url)
    builds, _ = get_api_page(url, headers, {
        "api-version": "7.1",
        "definitions": pipeline_id,
        "queryOrder": "startTimeDescending",
        "$top": 1,
    })
    return builds[0] if builds else {}


def write_pipeline_report(org_name: str, token: str,
                          project_name: str | None = None) -> Path:
    encoded_token = base64.b64encode(f":{token}".encode("utf-8")).decode("ascii")
    headers = get_request_headers(encoded_token)
    org_url = f"https://dev.azure.com/{quote(org_name, safe='')}"
    if project_name is None:
        projects_url = f"{org_url}/_apis/projects"
        logger.info("Getting all projects in organisation %s: %s", org_name, projects_url)
        projects = get_api_items(projects_url, headers)
        logger.info("Found %s projects in organisation %s", len(projects), org_name)
        project_names = [project["name"] for project in projects]
    else:
        project_names = [project_name]

    rows = []
    for name in project_names:
        project_url = f"{org_url}/{quote(name, safe='')}"
        definitions_url = f"{project_url}/_apis/build/definitions"
        logger.info("Getting pipelines for project %s: %s", name, definitions_url)
        definitions = get_api_items(definitions_url, headers, includeAllProperties="true")
        for definition in definitions:
            build = get_latest_build(project_url, headers, definition)
            rows.append(get_pipeline_row(definition, build))

    filename_parts = [org_name]
    if project_name is not None:
        filename_parts.append(project_name)
    filename_parts.extend(["pipelines", date.today().isoformat()])
    OUTPUT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    output_path = OUTPUT_DIRECTORY / ("+".join(filename_parts) + "+.csv")
    write_csv_rows(output_path, CSV_COLUMNS, rows)
    logger.info("Wrote %s pipelines to %s", len(rows), output_path)
    return output_path


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        import sys
        argv = sys.argv[1:]
    if argv and argv[0] == "agent-concurrency":
        from agent_concurrency import main as concurrency_main
        return concurrency_main(argv[1:], get_api_items)

    parser = ArgumentParser(
        prog="ado_pipeline_reporter",
        description="Export Azure DevOps pipeline definitions and latest builds to CSV.",
        epilog="For agent-job concurrency: ado_pipeline_reporter agent-concurrency --help",
        formatter_class=ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-o", "--organisation", "--org", required=True,
                        help="The name of the ADO organisation to be queried")
    parser.add_argument("-t", "--token", required=True,
                        help="The PAT token used to authenticate with Azure DevOps")
    parser.add_argument("-pj", "--project",
                        help="The project to query; omit to query all projects")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        write_pipeline_report(args.organisation, args.token, args.project)
    except (requests.RequestException, OSError, ValueError, KeyError) as error:
        logger.error("Unable to generate pipeline report: %s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

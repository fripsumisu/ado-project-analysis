"""Observed agent-job concurrency for the pipeline reporter."""

import base64
import calendar
import logging
import re
from argparse import ArgumentDefaultsHelpFormatter, ArgumentParser
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from csv_utils import OUTPUT_DIRECTORY, write_csv_rows
from requests_utils import get_request_headers


logger = logging.getLogger(__name__)
UTC = timezone.utc
API_VERSION = "7.1"
TIMESTAMP = re.compile(
    r"^(\d{4}-\d{2}-\d{2})(?:[Tt ](\d{2}:\d{2}:\d{2})"
    r"(?:\.(\d+))?([Zz]|[+-]\d{2}:\d{2}))?$"
)


@dataclass(frozen=True, order=True)
class Instant:
    """UTC datetime with an arbitrary-precision fractional second."""
    whole: datetime
    fraction: Decimal = Decimal(0)

    def seconds_since(self, other):
        delta = self.whole - other.whole
        return (Decimal(delta.days * 86400 + delta.seconds)
                + self.fraction - other.fraction)

    def isoformat(self):
        fraction = format(self.fraction, "f")[1:].rstrip("0").rstrip(".")
        return self.whole.strftime("%Y-%m-%dT%H:%M:%S") + fraction + "Z"


def parse_instant(value):
    if not isinstance(value, str):
        raise ValueError("timestamp must be an ISO 8601 string")
    match = TIMESTAMP.fullmatch(value)
    if not match:
        raise ValueError("timestamp must be an ISO 8601 date or timezone-aware timestamp")
    day, clock, fraction, zone = match.groups()
    text = day + "T" + (clock or "00:00:00") + ("+00:00" if not zone or zone.upper() == "Z" else zone)
    try:
        whole = datetime.fromisoformat(text).astimezone(UTC)
    except OverflowError as error:
        raise ValueError("timestamp is outside the supported UTC range") from error
    return Instant(whole, Decimal("0." + fraction) if fraction else Decimal(0))


def instant_from_datetime(value):
    value = value.astimezone(UTC)
    return Instant(value.replace(microsecond=0), Decimal(value.microsecond) / Decimal(1000000))


def subtract_months(end, months):
    index = end.whole.year * 12 + end.whole.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    if year < 1:
        raise ValueError("reporting period is outside the supported date range")
    day = min(end.whole.day, calendar.monthrange(year, month)[1])
    return Instant(end.whole.replace(year=year, month=month, day=day), end.fraction)


@dataclass(frozen=True)
class Job:
    project_id: str
    project: str
    pipeline_id: str
    pipeline: str
    build_id: str
    job_id: str
    name: str
    attempt: int
    agent: str
    pool_id: int
    pool: str
    start: Instant
    end: Instant


@dataclass
class Report:
    organisation: str
    start: Instant
    end: Instant
    snapshot: Instant
    projects: int = 0
    builds: int = 0
    jobs: list[Job] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    unresolved: int = 0
    incomplete: int = 0

    def warn(self, message, category=None):
        logger.warning("%s", message)
        self.issues.append(message)
        if category == "unresolved":
            self.unresolved += 1
        elif category == "incomplete":
            self.incomplete += 1


class Client:
    def __init__(self, organisation, token, list_items):
        self.org_url = f"https://dev.azure.com/{quote(organisation, safe='')}"
        encoded = base64.b64encode(f":{token}".encode("utf-8")).decode("ascii")
        self.headers = get_request_headers(encoded)
        self.list_items = list_items
        self.session = requests.Session()
        retry = Retry(total=4, connect=4, read=4, status=4, backoff_factor=0.5,
                      status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods=frozenset({"GET"}), respect_retry_after_header=True)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.queues = {}
        self.pools = {}

    def get(self, url, params=None):
        logger.debug("GET %s", url)
        response = self.session.get(url, headers=self.headers,
                                    params=params or {"api-version": API_VERSION}, timeout=30)
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError(f"Invalid object response from {url}")
        return body, response.headers

    def page(self, url, headers, params):
        body, headers = self.get(url, params)
        values = body.get("value")
        if not isinstance(values, list) or not all(isinstance(item, dict) for item in values):
            raise ValueError(f"Invalid list response from {url}")
        return values, headers.get("x-ms-continuationtoken")

    def list(self, url, **params):
        return self.list_items(url, self.headers, _get_page=self.page, **params)

    def pool_for_queue(self, project_url, queue_id):
        if not isinstance(queue_id, int) or isinstance(queue_id, bool) or queue_id <= 0:
            raise ValueError("invalid execution queue ID")
        key = (project_url, queue_id)
        if key not in self.queues:
            queue, _ = self.get(f"{project_url}/_apis/distributedtask/queues/{queue_id}")
            if queue.get("id") != queue_id:
                raise ValueError("execution queue identity does not match")
            pool_id = queue.get("pool", {}).get("id") if isinstance(queue.get("pool"), dict) else None
            if not isinstance(pool_id, int) or isinstance(pool_id, bool) or pool_id <= 0:
                raise ValueError("execution queue has no valid pool ID")
            self.queues[key] = pool_id
        pool_id = self.queues[key]
        if pool_id not in self.pools:
            pool, _ = self.get(f"{self.org_url}/_apis/distributedtask/pools/{pool_id}")
            if pool.get("id") != pool_id or not isinstance(pool.get("isHosted"), bool):
                raise ValueError("pool identity or hosting classification is missing")
            self.pools[pool_id] = pool
        return self.pools[pool_id]


def is_unauthorized(error):
    return isinstance(error, requests.HTTPError) and error.response is not None and error.response.status_code == 401


def fetch_timeline_records(client, project_url, build_id, report):
    base = f"{project_url}/_apis/build/builds/{build_id}/timeline"
    pending = [None]
    seen = set()
    records = []
    references = set()
    found = defaultdict(set)
    while pending:
        timeline_id = pending.pop()
        if timeline_id in seen:
            continue
        seen.add(timeline_id)
        url = base if timeline_id is None else f"{base}/{quote(timeline_id, safe='')}"
        try:
            body, _ = client.get(url)
            page = body.get("records")
            if not isinstance(page, list) or not all(isinstance(record, dict) for record in page):
                raise ValueError("invalid timeline records")
        except (requests.RequestException, ValueError) as error:
            if is_unauthorized(error):
                raise
            report.warn(f"Build {build_id}: timeline unavailable ({error})")
            continue
        records.extend(page)
        actual_timeline = body.get("id") or timeline_id
        if actual_timeline is not None:
            actual_timeline = str(actual_timeline)
            seen.add(actual_timeline)
            found[actual_timeline].update(
                (str(record.get("id")), str(record.get("attempt", 1))) for record in page
            )
        for record in page:
            if str(record.get("type", "")).lower() != "job":
                continue
            previous = record.get("previousAttempts") or []
            if not isinstance(previous, list):
                report.warn(f"Build {build_id}: invalid previous-attempt list", "incomplete")
                continue
            for attempt in previous:
                if not isinstance(attempt, dict) or not all(attempt.get(k) is not None for k in ("timelineId", "recordId", "attempt")):
                    report.warn(f"Build {build_id}: invalid previous-attempt reference", "incomplete")
                    continue
                if isinstance(attempt["timelineId"], str) and attempt["timelineId"]:
                    references.add((attempt["timelineId"], str(attempt["recordId"]), str(attempt["attempt"])))
                    pending.append(attempt["timelineId"])
                else:
                    report.warn(f"Build {build_id}: invalid previous-attempt timeline", "incomplete")
    for timeline_id, record_id, attempt in references:
        if (record_id, attempt) not in found[timeline_id]:
            report.warn(f"Build {build_id}: prior job {record_id} attempt {attempt} unavailable", "incomplete")
    return records


def collect_job(record, project_id, project, build, client, project_url, report):
    if str(record.get("type", "")).lower() != "job" or str(record.get("result", "")).lower() == "skipped":
        return None
    job_id = record.get("id")
    attempt = record.get("attempt", 1)
    context = f"Project {project}, build {build['id']}, job {job_id or '<missing>'}"
    if not job_id or not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
        report.warn(f"{context}: missing job identity or attempt", "incomplete")
        return None
    agent = record.get("workerName")
    queue_id = record.get("queueId")
    if not agent:
        if queue_id or record.get("startTime") or str(record.get("state", "")).lower() == "completed":
            report.warn(f"{context}: cannot verify agent allocation (may be agentless)", "unresolved")
        return None
    if not queue_id:
        report.warn(f"{context}: execution queue unavailable", "unresolved")
        return None
    try:
        start = parse_instant(record.get("startTime"))
        if record.get("finishTime"):
            end = parse_instant(record["finishTime"])
        elif str(record.get("state", "")).lower() == "inprogress":
            end = min(report.end, report.snapshot)
            if report.end > report.snapshot:
                report.warn(f"{context}: execution remains open at the analysis snapshot", "incomplete")
        else:
            report.warn(f"{context}: finish timestamp unavailable", "incomplete")
            return None
        if end <= start:
            raise ValueError("finish is not after start")
    except ValueError as error:
        report.warn(f"{context}: invalid or missing timestamps ({error})", "incomplete")
        return None
    start, end = max(start, report.start), min(end, report.end)
    if start >= end:
        return None
    try:
        pool = client.pool_for_queue(project_url, queue_id)
    except (requests.RequestException, ValueError) as error:
        if is_unauthorized(error):
            raise
        report.warn(f"{context}: execution pool unresolved ({error})", "unresolved")
        return None
    if pool["isHosted"]:
        return None
    definition = build.get("definition") if isinstance(build.get("definition"), dict) else {}
    if not definition.get("id"):
        report.warn(f"{context}: pipeline ID unavailable; distinct pipeline count is understated")
    return Job(str(project_id), project, str(definition.get("id", "")), str(definition.get("name", "")),
               str(build["id"]), str(job_id), str(record.get("name", "")), attempt, str(agent),
               pool["id"], str(pool.get("name") or pool["id"]), start, end)


def collect_report(client, organisation, start, end, snapshot):
    report = Report(organisation, start, end, snapshot)
    logger.info("Starting analysis for %s from %s to %s", organisation, start.isoformat(), end.isoformat())
    if end > snapshot:
        report.warn("Reporting period extends beyond the analysis snapshot; future executions are unknown")
    projects = client.list(f"{client.org_url}/_apis/projects")
    logger.info("Discovered %d accessible projects", len(projects))
    for project in projects:
        name, project_id = project.get("name"), project.get("id")
        if not name or not project_id:
            report.warn("Project listing contains a project without an ID or name")
            continue
        project_url = f"{client.org_url}/{quote(str(project_id), safe='')}"
        try:
            # No lower queue-time bound: a build may start before the reporting period.
            builds = client.list(f"{project_url}/_apis/build/builds",
                                 queryOrder="queueTimeDescending", maxTime=end.isoformat(),
                                 deletedFilter="includeDeleted")
        except (requests.RequestException, ValueError) as error:
            if is_unauthorized(error):
                raise
            report.warn(f"Project {name}: build listing unavailable ({error})")
            continue
        report.projects += 1
        logger.info("Project %s: discovered %d builds", name, len(builds))
        seen_builds = set()
        seen_jobs = set()
        for build in builds:
            build_id = build.get("id")
            if not isinstance(build_id, int) or isinstance(build_id, bool) or build_id <= 0:
                report.warn(f"Project {name}: build without valid ID")
                continue
            if build_id in seen_builds:
                continue
            seen_builds.add(build_id)
            if build.get("finishTime"):
                try:
                    if parse_instant(build["finishTime"]) <= start:
                        continue
                except ValueError:
                    report.warn(f"Project {name}, build {build_id}: invalid build finish timestamp")
            report.builds += 1
            if build.get("deleted"):
                report.warn(f"Project {name}, build {build_id}: build is deleted; historical data may be incomplete")
            records = fetch_timeline_records(client, project_url, build_id, report)
            for record in records:
                if str(record.get("type", "")).lower() != "job":
                    continue
                key = (build_id, str(record.get("id")), str(record.get("attempt", 1)))
                if record.get("id") and key in seen_jobs:
                    continue
                if record.get("id"):
                    seen_jobs.add(key)
                job = collect_job(record, project_id, name, build, client, project_url, report)
                if job:
                    report.jobs.append(job)
        logger.info("Project %s: processed %d builds so far; %d self-hosted jobs extracted",
                    name, report.builds, len(report.jobs))
    logger.info("Identified %d self-hosted pools", len({job.pool_id for job in report.jobs}))
    logger.info("Analysis collection complete")
    return report


def calculate_metrics(jobs, start, end):
    events = defaultdict(int)
    events[start] += 0
    events[end] += 0
    for job in jobs:
        events[job.start] += 1
        events[job.end] -= 1
    points = sorted(events)
    active = 0
    segments = []
    durations = defaultdict(Decimal)
    for index, point in enumerate(points[:-1]):
        active += events[point]
        next_point = points[index + 1]
        duration = next_point.seconds_since(point)
        if duration > 0:
            segments.append((point, next_point, active))
            durations[active] += duration
    peak = max(durations)
    periods = []
    for begin, finish, count in segments:
        if count == peak:
            if periods and periods[-1][1] == begin:
                periods[-1] = (periods[-1][0], finish)
            else:
                periods.append((begin, finish))
    total = sum((job.end.seconds_since(job.start) for job in jobs), Decimal(0))
    duration = end.seconds_since(start)
    elapsed = Decimal(0)
    percentile = 0
    for count, count_duration in sorted(durations.items()):
        elapsed += count_duration
        if elapsed >= duration * Decimal("0.95"):
            percentile = count
            break
    first = periods[0][0]
    return {
        "peak": peak, "first": first, "peak_duration": durations[peak], "periods": periods,
        "peak_jobs": [job for job in jobs if job.start <= first < job.end],
        "average": total / duration, "p95": percentile, "hours": total / Decimal(3600),
    }


def report_values(report):
    metrics = calculate_metrics(report.jobs, report.start, report.end)
    pools = defaultdict(list)
    for job in report.jobs:
        pools[job.pool_id].append(job)
    pool_rows = []
    for pool_id, jobs in sorted(pools.items()):
        pool_metrics = calculate_metrics(jobs, report.start, report.end)
        pool_rows.append((pool_id, jobs[0].pool, pool_metrics["peak"], len(jobs),
                          pool_metrics["hours"], len({job.agent for job in jobs}),
                          len({(job.project_id, job.pipeline_id) for job in jobs if job.pipeline_id})))
    completeness = "Partial" if report.issues else "Unverified"
    summary = [
        ("Organisation", report.organisation), ("Period-Start-UTC", report.start.isoformat()),
        ("Period-End-UTC", report.end.isoformat()), ("Snapshot-UTC", report.snapshot.isoformat()),
        ("Completeness", completeness), ("Projects-Analysed", report.projects),
        ("Self-Hosted-Pools", len(pools)), ("Builds-Examined", report.builds),
        ("Agent-Job-Executions", len(report.jobs)), ("Observed-Maximum-Concurrency", metrics["peak"]),
        ("First-Maximum-UTC", metrics["first"].isoformat()),
        ("Seconds-At-Maximum", metrics["peak_duration"]),
        ("Average-Concurrency", metrics["average"]), ("Time-Weighted-P95-Concurrency", metrics["p95"]),
        ("Agent-Execution-Hours", metrics["hours"]), ("Unresolved-Job-Records", report.unresolved),
        ("Incomplete-Job-Records", report.incomplete),
    ]
    return summary, pool_rows, metrics


def display_and_export(report, output):
    summary, pools, metrics = report_values(report)
    for key, value in summary:
        print(f"{key}: {value:.6f}" if isinstance(value, Decimal) else f"{key}: {value}")
    print("Per-pool metrics (pool peaks may occur at different times):")
    for pool_id, name, peak, jobs, hours, agents, pipelines in pools:
        print(f"  {name} (ID {pool_id}): peak={peak}, jobs={jobs}, hours={hours:.6f}, agents={agents}, pipelines={pipelines}")
    print("Maximum periods (UTC):")
    for start, end in metrics["periods"]:
        print(f"  [{start.isoformat()}, {end.isoformat()})")
    print("Jobs at first maximum:")
    for job in metrics["peak_jobs"]:
        print(f"  {job.project} / {job.pipeline} / build {job.build_id} / "
              f"{job.name} (job {job.job_id}, attempt {job.attempt}, pool {job.pool})")
    print("Observed concurrency is serviced demand; queued demand can be higher.")
    print("Historical retention, project visibility and historical queue attribution are not verified.")
    logger.info("Observed maximum %d, average %s, p95 %d", metrics["peak"], metrics["average"], metrics["p95"])
    if output:
        path = Path(output)
        sibling = lambda suffix: path.with_name(path.stem + suffix + ".csv")
        write_csv_rows(path, ("Metric", "Value"), summary)
        write_csv_rows(sibling("-pools"), ("Pool-ID", "Pool-Name", "Peak-Concurrency", "Job-Executions",
                       "Agent-Execution-Hours", "Distinct-Agents", "Distinct-Pipelines"), pools)
        write_csv_rows(sibling("-peak-periods"), ("Start-UTC", "End-UTC"),
                       ((a.isoformat(), b.isoformat()) for a, b in metrics["periods"]))
        write_csv_rows(sibling("-peak-jobs"),
                       ("Project-ID", "Project", "Pipeline-ID", "Pipeline", "Build-ID", "Job-ID",
                        "Job-Name", "Attempt", "Agent", "Pool-ID", "Pool-Name", "Start-UTC", "End-UTC"),
                       ((j.project_id, j.project, j.pipeline_id, j.pipeline, j.build_id, j.job_id,
                         j.name, j.attempt, j.agent, j.pool_id, j.pool, j.start.isoformat(), j.end.isoformat())
                        for j in metrics["peak_jobs"]))
        write_csv_rows(sibling("-issues"), ("Issue",), ((issue,) for issue in report.issues))


def main(argv, list_items):
    parser = ArgumentParser(prog="ado_pipeline_reporter agent-concurrency",
                            description="Analyse observed self-hosted agent-job concurrency.",
                            formatter_class=ArgumentDefaultsHelpFormatter)
    parser.add_argument("-o", "--organisation", "--org", required=True, help="Azure DevOps organisation")
    parser.add_argument("-t", "--token", required=True, help="Azure DevOps PAT")
    parser.add_argument("--months", type=int, default=3, help="Calendar months before the end")
    parser.add_argument("--from", dest="start", help="Inclusive UTC start date or timezone-aware timestamp")
    parser.add_argument("--to", dest="end", help="Exclusive UTC end date or timezone-aware timestamp")
    parser.add_argument("--output", default=OUTPUT_DIRECTORY / "concurrency.csv",
                        help="Summary CSV path; related CSV files use the same basename")
    parser.add_argument("--verbose", action="store_true", help="Enable diagnostic logging")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s: %(message)s")
    if args.verbose:
        logger.setLevel(logging.DEBUG)
    snapshot = instant_from_datetime(datetime.now(UTC))
    try:
        if args.months < 1:
            raise ValueError("--months must be positive")
        end = parse_instant(args.end) if args.end else snapshot
        start = parse_instant(args.start) if args.start else subtract_months(end, args.months)
        if start >= end:
            raise ValueError("reporting start must be before end")
        client = Client(args.organisation, args.token, list_items)
        try:
            report = collect_report(client, args.organisation, start, end, snapshot)
            display_and_export(report, args.output)
        finally:
            client.session.close()
    except (requests.RequestException, OSError, ValueError) as error:
        logger.error("Unable to analyse agent concurrency: %s", error)
        return 1
    return 0

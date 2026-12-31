# Azure DevOps Project Analysis
A simple command line app built around Python _requests_ calls to MS Azure Devops projects to get a summary of projects and repositories.  It also uses [GitPython](https://github.com/gitpython-developers/GitPython) to examine repo health.
Currently _WIP_

## Setup and tests

Python 3.10 or later is required. Install tox and run it from the repository root:

```shell
python -m pip install "tox>=4"
python -m tox
```

Tox creates its own environment in `.tox`, installs the dependencies in
`requirements.txt`, and runs all unittest modules in `src/test` whose names
contain `test`. The tests do not require Azure DevOps credentials.

## Project Reporter - Usage
The module [ado_project_reporter](src/ado_project_reporter.py) is a simple command line utility to be used for generating a report in JSON format summarising a project, along with it's constituent Git repos, managed in Microsoft's Azure DevOps CI/CD platform.
The script will use the ADO APIs to collate and summary of the project and associated code repositories before cloning each of these to local _temp_ directory and using the _GitPython_ library to collate some figures on numbers of branches, files, possible test files, and attempt to identify the numbers of associated test files.
**N.B.** this utility does still require ADO authentication via the personal [PAT](https://learn.microsoft.com/en-us/azure/devops/organizations/accounts/use-personal-access-tokens-to-authenticate?view=azure-devops) token method of _basic authentication_.

```terminaloutput
$ python -m ado_project_reporter
usage: Azure DevOps Project Analyser [-h] [-p PROXY] [-pu PROXYUSER] [-pp PROXYPSWD] [-pj PROJECT] [-o ORG] [-tk TOKEN]

A client script for querying an Azure Projects, collecting repo meta-data and compiling a JSON report of findings

options:
  -h, --help            show this help message and exit
  -p PROXY, --proxy PROXY
                        Optional, the URL of any proxy that may need to be used when calling out to ADO (default: None)
  -pu PROXYUSER, --proxyuser PROXYUSER
                        The username to be used with the specified proxy (default: None)
  -pp PROXYPSWD, --proxypswd PROXYPSWD
                        The user's password to be used with the specified proxy (default: None)
  -pj PROJECT, --project PROJECT
                        The name of the ADO project to be analysed (default: None)
  -o ORG, --org ORG     The name of the ADO organisation to be queried (default: None)
  -tk TOKEN, --token TOKEN
                        The name of the ADO PAT token to be used for authentication (default: None)
```

Invoking the module without a corporate proxy in the way, simply run the following:
```shell
python -m ado_project_reporter -pj <my-project-name> -o <my-ado-org> -tk <my-pat-token>
```
### CSV Summary
To summarise the ado-report JSON out further, there is the [project_summary_to_csv.py](src/project_summary_to_csv.py) for write a summary of each repo in the ADO project to a row in a csv file.
Be sure to update the input/output file names to suit. Generated summary CSV files are saved under the repository's `output` directory.


## ADO Pipeline Reporter - Usage
The [ado_pipeline_reporter](src/ado_pipeline_reporter.py) module exports pipeline definitions and their latest build information to a single CSV file. It requires Python 3.10+ and the existing `requests` dependency. Run it from the `src` directory:

```powershell
Set-Location src
python -m ado_pipeline_reporter -o <org-name> -t <pat-token> -pj "<project-name>"
```

`-o` / `--organisation` (also `--org`) and `-t` / `--token` are mandatory.
`-pj` / `--project` is optional; omit it to query all projects in the organisation:

```powershell
python -m ado_pipeline_reporter -o <org-name> -t <pat-token>
```

The PAT needs **Build (Read)** permissions and access to the projects being queried; organisation-wide reporting also needs **Project and Team (Read)** permissions to list projects.

Reports are written to the repository's `output` directory (created automatically), regardless of the working directory:
- One project: `<org-name>+<project-name>+pipelines+YYYY-MM-DD+.csv`
- All projects: `<org-name>+pipelines+YYYY-MM-DD+.csv`

The date is the local date of report generation. Running the same report again on the same day overwrites that file.
Each pipeline produces one row, with exactly these columns in order:

| CSV column | JSON property |
| --- | --- |
| Project-Name | Definition `project.name` |
| Pipeline-ID | Definition `id` |
| Pipeline-Name | Definition `name` |
| Pipeline-Status | Definition `queueStatus` |
| Pipeline-Type | Definition `type` |
| Pipeline-Created | Definition `createdDate`, date before `T` only |
| Agent-Pool | Definition `queue.name` |
| Date-Time-Last-Built | Build `startTime`, formatted as `YYYY-MM-DDTHH:MM:SS` |
| Last-Build-Status | Build `status` (not `result`) |

The reporter uses API version 7.1, follows continuation tokens for projects and definitions, and requests full definition properties.
For each pipeline, it queries `build/builds` with `definitions=<pipeline-id>`, `queryOrder=startTimeDescending`, and `$top=1`. Azure DevOps requires the pipeline ID as a **query parameter**; `build/builds/<id>` instead retrieves a build by its build ID.
Missing or null properties are empty CSV cells, and pipelines without builds have empty last-build cells. Empty projects still produce a header-only report.
UTF-8 CSV output uses Python's standard `csv` escaping for commas, quotes, and newlines.

INFO logs identify the organisation-wide project lookup and project count, each project's pipeline lookup, and each named pipeline's last-build lookup. API and file errors are logged and return a nonzero exit code.

Run the focused unit tests from the repository root:

Test JSON/CSV resources belong under `src\test\resources`. These tests use in-memory JSON data and generate CSV files in automatically cleaned temporary subdirectories of `src\test\resources`, not the application's `output` directory.

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m unittest discover -s src\test -p test_ado_pipeline_reporter.py
```

### Self-hosted agent-job concurrency

The pipeline reporter also provides `agent-concurrency`. From `src`, for example:

```powershell
python -m ado_pipeline_reporter agent-concurrency -o <org-name> -t <pat-token>
python -m ado_pipeline_reporter agent-concurrency -o <org-name> -t <pat-token> --months 6
python -m ado_pipeline_reporter agent-concurrency -o <org-name> -t <pat-token> --from 2026-09-01 --to 2026-12-01 --verbose
```

`--organisation` / `--org` and `--token` use the same organisation and PAT as the existing reporter.
Use a PAT with **Project and Team (Read)**, **Build (Read)** and **Agent Pools (Read)** permissions,
plus access to every project, build timeline, project agent queue and organisation pool to be analysed.
Avoid exposing PATs in shell history or process listings. `--verbose` enables diagnostic logging.

The default period is the preceding three calendar months ending at the UTC execution timestamp;
`--months` changes the number of months. Calendar subtraction clamps the day to the last day of
the target month. `--to` overrides the end and `--from` overrides the start independently. If
only `--to` is given, the start is `--months` before that end; if only `--from` is given, the
end is the execution timestamp. Dates mean midnight UTC; timestamps must include `Z` or a numeric
UTC offset. Intervals are half-open `[start, end)`, preserve fractional seconds, and must have
start before end.

The command uses Azure DevOps Services REST API 7.1: organisation projects, each project's
builds, build timelines (including referenced previous-attempt timelines), project Distributed
Task queues, and organisation Distributed Task pools. It follows continuation tokens, applies
HTTP timeouts, and retries transient failures and rate limits with backoff. It lists builds
queued before the period end without a lower bound, including visible deleted builds, so builds
that began before the period are not excluded by a start-time filter. Builds known to have
finished before the period are skipped. This can require a large number of API requests. Classic
release executions and other workloads not represented by the Build API are outside this scope.

Each timeline `Job` record with a worker, start time and execution `queueId` is attributed via
that project's queue to the organisation pool; the pool's `isHosted` flag excludes
service-managed pools. Microsoft documents `isHosted` as service-managed, so validate
the classification of managed or elastic pool types separately; it is not an independent
historical record of infrastructure ownership. No attribution is made from the pipeline definition's current pool or
from an agent name. Queue and pool lookup reflects the metadata available **now**: a deleted,
inaccessible or changed historical queue or pool can prevent or invalidate attribution. Agentless
jobs are not counted; records without sufficient information to distinguish an agentless job
from an incompletely recorded agent job are reported as unresolved. Skipped jobs are excluded.
Timeline job start and finish are used as execution boundaries, not build run timestamps or
queue timestamps. The public timeline schema describes these as record times; it does not
independently guarantee the agent-allocation boundary. Queue wait is therefore not reported or
added to concurrency. Distinct attempts are counted independently and duplicate records are
deduplicated by project, build, record ID and attempt. A referenced prior attempt that cannot be
retrieved is reported as incomplete.

Job intervals are clipped to the reporting period. A job still in progress at collection is
counted through the earlier of the period end and the analysis snapshot; if the requested end
is in the future, its unknown remainder is flagged incomplete. Other jobs with missing or
malformed timestamps are excluded and flagged, rather than assumed to run to the end. Events at
the same timestamp are combined so jobs ending there do not overlap jobs starting there.
The report includes the observed organisation-wide peak and its first timestamp, all periods
and total seconds at that peak, and the contributing jobs; the time-weighted average and 95th
percentile; execution hours; and per-pool peak, jobs, hours, distinct observed agent names and
distinct project/pipeline IDs. Agent names are not stable identities, so the agent count is a
count of names rather than a verified count of physical machines. Individual pool peaks can
occur at different times and must not be added to obtain the organisation-wide peak.

The result is **observed serviced demand**, not total demand: jobs waiting for agents or
parallel-job capacity can make demand higher. It is not necessarily an exact historical maximum.
The report is **Partial** when an API failure, missing prior attempt, deleted build, unresolved
job or other detected problem affects the analysis; warnings identify the affected records.
Otherwise it is **Unverified**, not Complete, because project visibility, expired or permanently
deleted build/timeline history and historical queue mapping cannot be proven from these APIs.
Successful empty responses do not prove history is complete. Compare the period with the
organisation's retention policies and permissions before making capacity decisions.

By default, the summary is written to the repository's `output/concurrency.csv`, regardless of
the working directory. Use `--output PATH` to select a different summary path. Sibling files using the same basename
and `-pools.csv`, `-peak-periods.csv`, `-peak-jobs.csv` and `-issues.csv` suffixes contain the
per-pool, peak-period, first-peak job and diagnostic records respectively. Timestamps are ISO
8601 UTC. Output may contain project, pipeline and agent names, but never PATs.

## ADO Repo Branch Reporter - Usage
This module [ado_repo_branch_reporter](src/ado_repo_branch_reporter.py) offers a quick and easy means to extract a list of branches (refs) created against a specified Git repo whose remote is managed an ADO project.
Once again this is a command-line script which as well as listing remote branches to a csv file for analysis, can also be used for the bulk removal of dead or dormant branches.
Therefore, the script has one mandatory argument, _--option_ or _-opt_ which accepts one of two values - _list_ or _prune_ to delete obsolete branch refs from the remote.
```shell
$ python -m ado_repo_branch_reporter -h
usage: Azure DevOps Repo Branch Manager [-h] -opt {list,prune} -r REPO [-b BRANCH] [-d DIR] [-f FILE] [-p PROXY] [-pu PROXYUSER] [-pp PROXYPSWD] [-pj PROJECT] [-o ORG] [-tk TOKEN]

A client script for querying Git repos managed in a specified Azure DevOps project remote. The script currently supports the listing and pruning of branches in a specified repo.

options:
  -h, --help            show this help message and exit
  -opt {list,prune}, --option {list,prune}
                        Mandatory: The script modal option: list current branches to csv or prune specified branches listed in the specified csv file. (default: list)
  -r REPO, --repo REPO  Mandatory: ADO Git repository to be queried. (default: None)
  -b BRANCH, --branch BRANCH
                        Optional, the name of the Git branch to be referenced. (default: None)
  -d DIR, --dir DIR     Optional, directory holding the branch CSV file to prune. (default: repository output directory)
  -f FILE, --file FILE  Optional, the name of the csv file holding the branch names. (default: None)
  -p PROXY, --proxy PROXY
                        Optional, the URL of any proxy that may need to be used when calling out to ADO. (default: None)
  -pu PROXYUSER, --proxyuser PROXYUSER
                        The username to be used with the specified proxy. (default: None)
  -pp PROXYPSWD, --proxypswd PROXYPSWD
                        The user password to be used with the specified proxy. (default: None)
  -pj PROJECT, --project PROJECT
                        The name of the ADO project to be analysed. (default: None)
  -o ORG, --org ORG     The name of the ADO organisation to be queried. (default: None)
  -tk TOKEN, --token TOKEN
                        The name of the ADO PAT token to be used for authentication. (default: None)

```
Listing repos...
Generated branch CSV files are saved under the repository's `output` directory, regardless of the working directory.
```shell
python -m ado_repo_branch_reporter -opt list -r <repo-name> -pj <ado-project> -o <ado-org-name> -tk <pat-token>
```
Pruning unwanted branches as per a list in _my-branches-prune.csv_...
```shell
python -m ado_repo_branch_reporter -opt prune -f my-branches-prune.csv -r <repo-name> -pj <ado-project> -o <ado-org-name>  -tk <pat-token>
```

## Working behind a proxy server
For those working behind a corporate proxy, be sure to provide the details of your company's proxy server along with any ID and password needed to authenticate with that proxy. 
```shell
python -m ado_project_reporter -p <my-co-proxy-url> -pu <proxy-username> -pp <user-password> -pj <my-project-name> -o <my-ado-org> -tk <my-pat-token>
```
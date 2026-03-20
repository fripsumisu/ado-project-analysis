# Azure DevOps Project Analysis
A simple command line app built around Python _requests_ calls to MS Azure Devops projects to get a summary of projects and repositories.  It also uses [GitPython](https://github.com/gitpython-developers/GitPython) to examine repo health.
Currently _WIP_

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
Be sure to update the input/output file names to suit.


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
  -d DIR, --dir DIR     Optional, relative path of the directory to hold the csv file of repo branches. (default: ../output)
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
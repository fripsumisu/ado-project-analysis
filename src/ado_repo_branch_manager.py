import csv
import json
from http.client import HTTPException

import requests
from requests import RequestException, HTTPError


def get_repo_id(repo_name: str,
                ado_org: str,
                ado_project: str,
                headers: dict,
                **proxies):
    project_url = f"https://dev.azure.com/{ado_org}/{ado_project}/_apis/git/repositories/?api-version=7.1"

    try:
        if proxies is None:
            proj_response = requests.get(url=f"{project_url}", headers=headers)
            proj_response.raise_for_status()
        else:
            proj_response = requests.get(url=f"{project_url}",
                                         headers=headers,
                                         proxies=proxies)
            proj_response.raise_for_status()
    except RequestException as req_err:
        print(f"ERROR - unable to connect to Azure DevOps repo API: \n{req_err}")
    except HTTPException as http_err:
        print(f"ERROR - http error connecting with ADO endpoint: \n{http_err}")
    except HTTPError as http_err:
        print("HTTP Error")
        print(http_err.args[0])
    else:
        json_response = json.loads(proj_response.text)
        list_of_repos = json_response["value"]
        repo_id = None
        for repo in list_of_repos:
            if repo["name"] == repo_name:
                print(f"Found repo with name: {repo['name']} and id: {repo['id']}")
                repo_id = repo["id"]
                break
        return repo_id


def get_branch_summary(ado_org: str,
                       ado_project: str,
                       repo_id: str,
                       headers: dict,
                       **proxies):
    repo_url = f"https://dev.azure.com/{ado_org}/{ado_project}/_apis/git/repositories/{repo_id}/refs/?api-version=7.1"

    try:
        print(f"Getting branch summary for {repo_url}")
        ado_response = requests.get(url=repo_url,
                                    headers=headers,
                                    proxies=proxies)
        ado_response.raise_for_status()

    except RequestException as req_err:
        print(f"ERROR - unable to connect to Azure DevOps repo API: \n{req_err}")
    except HTTPException as http_err:
        print(f"ERROR - http error connecting with ADO endpoint: \n{http_err}")
    except HTTPError as http_err:
        print("HTTP Error")
        print(http_err.args[0])
    else:
        return json.loads(ado_response.text)


def write_csv_branch_summary(directory: str, repo_name: str, ado_branch_summary: dict):
    # Get a list of branches
    branch_list = ado_branch_summary['value']
    print(str(len(branch_list)) + " git refs found on the repo's remote")

    # Define the headers
    headers = ["Branch_Name", "Branch_Id", "Branch_Creator"]
    # Create and write to the CSV file
    report_filename_csv = f"{directory}/{repo_name}.branches.csv"
    with open(report_filename_csv, mode="w", newline="", encoding="utf-8") as f:
        print(f"Writing branch summary to file: {report_filename_csv}")
        writer = csv.writer(f)
        # Write the header row
        writer.writerow(headers)
        for branch in branch_list:
            writer.writerow(get_branch_row(branch_obj=branch))


def get_branch_row(branch_obj: dict):
    branch_ref = branch_obj["name"]
    branch_name = branch_ref.removeprefix("refs/heads/")
    row = [
        branch_name,
        branch_obj["objectId"],
        branch_obj["creator"]["displayName"]
    ]
    return row


def prune_branches_from_csv(directory: str,
                            csv_file: str,
                            repo_name: str,
                            repo_id: str,
                            ado_org: str,
                            ado_project: str,
                            headers: dict,
                            **proxies):
    rows = []
    file_to_read = f"{directory}/{csv_file}"
    print(f"Parsing rows from csv file: {file_to_read}")
    with open(file_to_read, mode='r', newline='', encoding='utf-8') as csvfile:
        reader = csv.DictReader(csvfile)
        for row in reader:
            rows.append(dict(row))
    print("Found " + str(len(rows)) + f" branches in file {file_to_read}")
    if "Branch_Name" in rows[0] and "Branch_Id" in rows[0]:
        branch_json_array = build_branch_json_array(branch_list=rows)
        delete_branches_from_ado_repo(branch_array=branch_json_array,
                                      repo_id=repo_id,
                                      ado_org=ado_org,
                                      ado_project=ado_project,
                                      headers=headers,
                                      proxies=proxies)
    else:
        print(f"ERROR: File {file_to_read} does not contain a header row with Branch_Name and Branch_Id columns!")


def build_branch_json_array(branch_list: list):
    branch_json_array = []
    for branch in branch_list:
        ref_object = {
            "name": "refs/heads/" + branch["Branch_Name"],
            "oldObjectId": branch["Branch_Id"],
            "newObjectId": "0000000000000000000000000000000000000000"
        }
        branch_json_array.append(ref_object)

    return branch_json_array


def delete_branches_from_ado_repo(branch_array: list[dict],
                                  repo_id: str,
                                  ado_org: str,
                                  ado_project: str,
                                  headers: dict,
                                  **proxies):
    repo_url = f"https://dev.azure.com/{ado_org}/{ado_project}/_apis/git/repositories/{repo_id}/refs/?api-version=7.1"
    try:
        print(f"Deleting branches from {repo_url}")
        ado_response = requests.post(url=repo_url,
                                     headers=headers,
                                     json=branch_array,
                                     proxies=proxies)
        ado_response.raise_for_status()

    except RequestException as req_err:
        print(f"ERROR - unable to connect to Azure DevOps repo API: \n{req_err}")
    except HTTPException as http_err:
        print(f"ERROR - http error connecting with ADO endpoint: \n{http_err}")
    except HTTPError as http_err:
        print("HTTP Error")
        print(http_err.args[0])
    else:
        print("Acknowledgement from ADO remote:")
        json_response = json.loads(ado_response.text)
        ref_list = json_response["value"]
        for ref in ref_list:
            print(ref["name"] + ": updateStatus = " + ref["updateStatus"])
        print("Update count = " + str(json_response["count"]))
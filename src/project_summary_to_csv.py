import json
from csv_utils import OUTPUT_DIRECTORY, write_csv_rows


def read_json_file(file_path: str):
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            json_data = json.load(f)
        return json_data
    except FileNotFoundError:
        print(f"Error: The file '{file_path}' was not found.")
    except json.JSONDecodeError:
        print(f"Error: The file '{file_path}' does not contain valid JSON.")
    except Exception as e:
        print(f"An unexpected error occurred: {e}")


def write_csv_summary(json_summary):
    # Get list of repos
    repo_list = json_summary["projectRepos"]
    # Define the headers
    headers = ["Repo_Name", "Repo_Size", "URL", "Mainline_Branch", "Latest_Commit_By", "Latest_Commit_Date",
               "Last_Mainline_Commit",
               "Number_Of_Branches", "Branch_Analysed", "Lines_of_Code", "Num_Files", "Num_Unreadable_Files", "Num_Test_Files", "Num_Tests",
               "Num_Dud_Tests"]

    # Create and write to the CSV file
    write_csv_rows(report_filename_csv, headers,
                   (get_repo_row(repo_obj=repo) for repo in repo_list))


def get_repo_row(repo_obj):

    if repo_obj["size"] > 0:
        num_tests = 0
        num_dud_tests = 0
        test_file_list = repo_obj["possibleTestFiles"]
        for test_file in test_file_list:
            num_tests = num_tests + test_file["possibleTests"]
            num_dud_tests = num_dud_tests + test_file["possibleDudTests"]

        row = [
            repo_obj["name"],
            repo_obj["size"],
            repo_obj["cloneUrl"],
            repo_obj["defaultBranch"],
            repo_obj["lastCommitBy"],
            repo_obj["lastCommitTimeStamp"],
            repo_obj["lastCommitToMainline"],
            repo_obj["remoteBranches"],
            repo_obj["branchAnalysed"],
            repo_obj["linesOfCode"],
            repo_obj["numberOfFiles"],
            repo_obj["unreadableFiles"],
            len(repo_obj["possibleTestFiles"]),
            num_tests,
            num_dud_tests
        ]
    else:
        row = [
            repo_obj["name"],
            repo_obj["size"],
            repo_obj["cloneUrl"]
        ]
    return row


# Assume this file name in the local directory
report_summary_json = "digital-customer-data.json"
report_filename_csv = OUTPUT_DIRECTORY / "digital-customer-data.csv"

if __name__ == "__main__":
    project_json = read_json_file(file_path=report_summary_json)
    write_csv_summary(project_json)

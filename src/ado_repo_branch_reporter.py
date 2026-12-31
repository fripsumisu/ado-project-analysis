import base64
import sys
from argparse import ArgumentDefaultsHelpFormatter, ArgumentParser
import requests_utils as req_utils
import ado_repo_branch_manager as arbm
from csv_utils import OUTPUT_DIRECTORY

parser = ArgumentParser(prog="Azure DevOps Repo Branch Manager",
                        description="A client script for querying Git repos managed in a specified Azure DevOps project remote. The script currently supports the listing and pruning of branches in a specified repo.",
                        formatter_class=ArgumentDefaultsHelpFormatter)
parser.add_argument("-opt", "--option",
                    help="Mandatory: The script modal option: list current branches to csv or prune specified branches listed in the specified csv file.",
                    required=True,
                    choices=['list', 'prune'],
                    default="list")
parser.add_argument("-r", "--repo",
                    help="Mandatory: ADO Git repository to be queried.",
                    required=True)
parser.add_argument("-b", "--branch",
                    help="Optional, the name of the Git branch to be referenced.")
parser.add_argument("-d", "--dir",
                    help="Optional, directory holding the branch CSV file to prune.",
                    default=str(OUTPUT_DIRECTORY))
parser.add_argument("-f", "--file",
                    help="Optional, the name of the csv file holding the branch names.")
parser.add_argument("-p", "--proxy",
                    help="Optional, the URL of any proxy that may need to be used when calling out to ADO.")
parser.add_argument("-pu", "--proxyuser",
                    help="The username to be used with the specified proxy.")
parser.add_argument("-pp", "--proxypswd",
                    help="The user's password to be used with the specified proxy.")
parser.add_argument("-pj", "--project",
                    help="The name of the ADO project to be analysed.")
parser.add_argument("-o", "--org",
                    help="The name of the ADO organisation to be queried.")
parser.add_argument("-tk", "--token",
                    help="The name of the ADO PAT token to be used for authentication.")
args = parser.parse_args()

# Cmd line script starts.......
if args.project is None or args.org is None or args.token is None:
    parser.print_help()
    print(sys.stderr.write(f"ERROR: the script is missing mandatory command line arguments!\n"))
else:
    pat = args.token
    encoded_token = str(base64.b64encode(bytes(':' + pat, 'ascii')), 'ascii')
    req_headers = req_utils.get_request_headers(token=encoded_token)

    proxy_arg = args.proxy
    option_arg = args.option
    ado_org = args.org
    ado_project = args.project
    repo_name = args.repo
    repo_id = None
    working_dir = args.dir
    proxies = {}
    if proxy_arg is not None:
        proxies = req_utils.build_proxies(proxy_user=args.proxyuser,
                                          proxy_pswd=args.proxypswd,
                                          proxy_endpoint=proxy_arg)

    repo_id = arbm.get_repo_id(ado_org=ado_org,
                               ado_project=ado_project,
                               repo_name=repo_name,
                               headers=req_headers,
                               proxies=proxies)

    if option_arg == "list":
        if repo_id is not None:
            branch_summary = arbm.get_branch_summary(ado_org=ado_org,
                                                     ado_project=ado_project,
                                                     repo_id=repo_id,
                                                     headers=req_headers,
                                                     proxies=proxies)

            arbm.write_csv_branch_summary(directory=str(OUTPUT_DIRECTORY),
                                          repo_name=repo_name,
                                          ado_branch_summary=branch_summary)
        else:
            print("ERROR - Unable to find repo details")

    elif option_arg == "prune":
        if repo_id is not None:
            print("DEBUG - Pruning branches listed in the specified csv file.")
            arbm.prune_branches_from_csv(directory=working_dir,
                                         csv_file=args.file,
                                         ado_org=ado_org,
                                         ado_project=ado_project,
                                         repo_name=repo_name,
                                         repo_id=repo_id,
                                         headers=req_headers,
                                         proxies=proxies)
        else:
            print("ERROR - Unable to find repo details")

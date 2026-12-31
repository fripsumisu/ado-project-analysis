import unittest
from unittest.mock import patch

from src import git_repo_analyser


class AdoRepoAnalyserTest(unittest.TestCase):

    @patch.object(git_repo_analyser.os.path, 'exists', return_value=False)
    @patch.object(git_repo_analyser, 'Repo')
    def test_get_repo_stats(self, repo_class, _exists):
        sample_repo = {
            'cloneUrl': 'https://myorg@dev.azure.com/my-org/my-project/_git/my-repo',
            'defaultBranch': 'refs/heads/develop',
            'name': 'my-repo',
            'repoId': 'd48cdc92-6b3c-486f-aa27-e635ea5ad617',
            'size': 19969047
        }
        repo = repo_class.clone_from.return_value
        repo.git.for_each_ref.return_value = "'origin/develop'\n'origin/feature'"
        repo.git.log.return_value = ""
        repo.active_branch.name = "develop"
        repo.active_branch.commit.author.email = "developer@example.com"
        repo.active_branch.commit.authored_date = 0
        repo.commit.return_value.committed_date = 0

        updated_repo = git_repo_analyser.get_repo_stats(git_repo_summary=sample_repo)

        repo_class.clone_from.assert_called_once_with(sample_repo['cloneUrl'], '/temp/my-repo')
        repo.remotes.origin.fetch.assert_called_once()
        self.assertEqual(updated_repo['remoteBranches'], 2)


if __name__ == '__main__':
    unittest.main()

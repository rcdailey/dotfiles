import unittest
from unittest import mock

from click.testing import CliRunner
from gh_review import reply


def _context(is_outdated: bool) -> dict:
    thread = {
        "id": "PRRT_thread",
        "isOutdated": is_outdated,
        "comments": {"nodes": [{"databaseId": 222}]},
    }
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "reviews": {"nodes": [{"id": "PRR_pending"}]},
                    "reviewThreads": {"nodes": [thread]},
                }
            }
        }
    }


REPLY_RESULT = {
    "data": {
        "addPullRequestReviewThreadReply": {
            "comment": {
                "databaseId": 333,
                "url": "https://github.com/owner/repo/pull/7#discussion_r333",
                "pullRequestReview": {"id": "PRR_pending", "state": "PENDING"},
            }
        }
    }
}


class ReplyOutdatedThreadTest(unittest.TestCase):
    def _run(self, is_outdated: bool) -> str:
        with (
            mock.patch.object(reply, "gh_graphql", return_value=_context(is_outdated)),
            mock.patch.object(reply, "gh_graphql_mutation", return_value=REPLY_RESULT),
        ):
            result = CliRunner().invoke(
                reply.cli, ["owner/repo", "7", "222", "--body", "Still open"]
            )
        self.assertEqual(result.exit_code, 0, result.output)
        return result.output

    def test_warns_when_thread_is_outdated(self) -> None:
        self.assertIn("outdated", self._run(is_outdated=True))

    def test_no_warning_on_current_thread(self) -> None:
        self.assertNotIn("outdated", self._run(is_outdated=False))


if __name__ == "__main__":
    unittest.main()

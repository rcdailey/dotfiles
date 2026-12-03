"""Show the open PRs a pull request is stacked on."""

from __future__ import annotations

import textwrap

import click

from gh_review._click import RepoCommand
from gh_review._errors import GhError, die
from gh_review._gh import gh_graphql, split_repo
from gh_review._stack import OPEN_PRS_FIELDS, format_stack, stack_below, stack_parents

_STACK_QUERY = (
    textwrap.dedent("""\
    query($owner:String!, $repo:String!, $number:Int!) {
      repository(owner:$owner, name:$repo) {
        pullRequest(number:$number) { number baseRefName }
        %s
      }
    }""")
    % OPEN_PRS_FIELDS
)


@click.command(cls=RepoCommand)
@click.argument("repo", metavar="[REPO]")
@click.argument("number", type=int)
def cli(repo: str, number: int) -> None:
    """Show the open PRs a pull request is stacked on, bottom first."""
    owner, name = split_repo(repo)
    try:
        data = gh_graphql(_STACK_QUERY, owner=owner, repo=name, number=str(number))
    except GhError as exc:
        die(str(exc))

    repository = data["data"]["repository"]
    pr = repository["pullRequest"]
    if not pr:
        die(f"PR #{number} not found in {repo}")
    below = stack_below(number, pr["baseRefName"], stack_parents(repository))
    click.echo(format_stack(below) if below else "not stacked")

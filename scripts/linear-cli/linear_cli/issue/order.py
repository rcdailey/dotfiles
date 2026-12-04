"""`issue order`: put issues in work order, moving only those out of sequence."""

from __future__ import annotations

import click

from linear_cli._errors import LinearError
from linear_cli._resolve import Batch
from linear_cli.issue._work_order import work_order_moves

# Each attempt reads positions and writes the moves; a final read must confirm the order.
_ORDER_ATTEMPTS = 3
_MIN_ORDERED = 2


@click.command("order")
@click.argument("issue_ids", nargs=-1, required=True)
@click.option(
    "--sub-issues",
    is_flag=True,
    help=(
        "Order among their shared parent's sub-issues; without it, the order applies in every "
        "manually ordered list (project, milestone, team, cycle)."
    ),
)
def order(issue_ids: tuple[str, ...], sub_issues: bool) -> None:
    """Put issues in work order, first to last; moves only issues out of sequence."""
    if len(issue_ids) < _MIN_ORDERED:
        raise click.UsageError("name at least two issues, first to last")
    field = "subIssueSortOrder" if sub_issues else "sortOrder"
    nodes = _order_nodes(issue_ids, field)
    identifiers = [node["identifier"] for node in nodes]
    if len({node["id"] for node in nodes}) < len(nodes):
        raise LinearError(f"each issue may appear once: {' '.join(identifiers)}")
    parents = [(node.get("parent") or {}).get("identifier") for node in nodes]
    if sub_issues and (None in parents or len(set(parents)) > 1):
        listing = ", ".join(
            f"{i} -> {p or 'none'}" for i, p in zip(identifiers, parents, strict=True)
        )
        raise LinearError(f"--sub-issues needs issues with one shared parent; parents: {listing}")
    scope = f" under {parents[0]}" if sub_issues else ""

    # Reads shortly after a write can return positions from before it, so success is reported
    # only once a read after the last write shows the requested order.
    moved: set[int] = set()
    for attempt in range(_ORDER_ATTEMPTS):
        if attempt:
            nodes = _order_nodes(issue_ids, field)
        positions = [node.get(field) for node in nodes]
        moves = work_order_moves(positions)
        if not moves:
            break
        final = [moves.get(index, position) for index, position in enumerate(positions)]
        for index in range(1, len(final)):
            if not final[index - 1] < final[index]:
                raise LinearError(
                    f"no room to place {identifiers[index]} after {identifiers[index - 1]}; "
                    "their positions are too close"
                )
        _apply_positions(nodes, field, moves)
        moved.update(moves)
    else:
        raise LinearError(
            f"Linear still reports {' '.join(identifiers)} out of order; rerun the command"
        )

    if not moved:
        click.echo(f"already in order{scope}: {' '.join(identifiers)}")
        return
    click.echo(f"ordered{scope}: {' '.join(identifiers)}")
    click.echo(f"moved: {' '.join(identifiers[index] for index in sorted(moved))}")


def _order_nodes(issue_refs: tuple[str, ...], field: str) -> list[dict]:
    """Read each issue's ID, identifier, parent, and position ``field`` in one request."""
    batch = Batch()
    getters = [
        batch.issue(ref, f"id identifier {field} parent {{ identifier }}") for ref in issue_refs
    ]
    batch.run()
    return [get() for get in getters]


def _apply_positions(nodes: list[dict], field: str, moves: dict[int, float]) -> None:
    """Write new positions for the moved issues in one mutation request; a failure moves none."""
    mutation = Batch("mutation")
    for index, position in moves.items():
        mutation.add(
            "issueUpdate(id: $id, input: $input) { success }",
            {
                "id": ("String!", nodes[index]["id"]),
                "input": ("IssueUpdateInput!", {field: position}),
            },
        )
    mutation.run()
    if not mutation.all_succeeded():
        raise LinearError("issue order update failed")

"""Choose which issues move, and to what positions, to put issues in a requested order.

Linear orders manual lists by a floating-point position per issue (sortOrder, or
subIssueSortOrder among a parent's sub-issues): lower comes first.
"""

from __future__ import annotations

# Largest gap between a moved issue and the kept issue it follows. Positions Linear assigns
# are typically hundreds apart, so a moved issue rarely passes an issue that was not named.
_ORDER_STEP = 1.0


def work_order_moves(positions: list[float | None]) -> dict[int, float]:
    """Return new positions, by index, for the issues that must move so positions increase.

    The longest run of issues already in sequence keeps its positions; on ties the run that
    keeps later issues wins, so `order A B` with B first moves A next to B. Every other issue
    moves just after the kept issue before it, or just before the next kept issue when it
    precedes them all. Issues without a position always move. The caller must check that the
    result increases: floating-point positions can run out of room between close neighbors.
    """
    count = len(positions)
    # run[i]: length of the longest increasing run of positioned issues that starts at i.
    run = [0] * count
    successor: list[int | None] = [None] * count
    for i in reversed(range(count)):
        start_position = positions[i]
        if start_position is None:
            continue
        run[i] = 1
        for j in range(i + 1, count):
            position = positions[j]
            if position is not None and position > start_position and run[j] + 1 >= run[i]:
                run[i], successor[i] = run[j] + 1, j
    kept: set[int] = set()
    start = max(range(count), key=lambda i: (run[i], i))
    cursor: int | None = start if run[start] else None
    while cursor is not None:
        kept.add(cursor)
        cursor = successor[cursor]

    moves: dict[int, float] = {}
    index = 0
    while index < count:
        if index in kept:
            index += 1
            continue
        end = index
        while end < count and end not in kept:
            end += 1
        size = end - index
        # A moved group sits between kept issues, so its neighbors keep their positions.
        low = positions[index - 1] if index else None
        high = positions[end] if end < count else None
        if low is not None and high is not None:
            step = min(_ORDER_STEP, (high - low) / (size + 1))
            values = [low + step * (n + 1) for n in range(size)]
        elif low is not None:
            values = [low + _ORDER_STEP * (n + 1) for n in range(size)]
        elif high is not None:
            values = [high - _ORDER_STEP * (size - n) for n in range(size)]
        else:
            values = [_ORDER_STEP * n for n in range(size)]
        moves.update(zip(range(index, end), values, strict=True))
        index = end
    return moves

from bisect import bisect_left
from datetime import timedelta
from heapq import heappop, heappush
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from erivo.domains.pipeline.normalize import Normalized


def allowed_count(
    previous: int,
    batch_size: int,
    limit: int,
    is_new: bool = False,
) -> int:
    remaining = max(limit - previous, 0)
    if is_new:
        remaining = max(remaining, 1)
    return min(batch_size, remaining)


def select_examples(events: list["Normalized"], count: int) -> list["Normalized"]:
    """Choose from one over-cap batch bucket with at least two available slots."""
    if count == 2:
        return [events[0], events[-1]]

    last = len(events) - 1
    selected = {0, last}
    seen = {(events[i].release, events[i].environment) for i in selected}
    for i in range(1, last):
        event = events[i]
        key = (event.release, event.environment)
        if key not in seen:
            seen.add(key)
            selected.add(i)
            if len(selected) == count:
                break

    if len(selected) < count:
        _fill_time_gaps(events, selected, count)
    return [events[i] for i in sorted(selected)]


def _fill_time_gaps(events: list["Normalized"], selected: set[int], count: int) -> None:
    order = sorted(range(len(events)), key=lambda i: events[i].timestamp)
    times = [events[i].timestamp for i in order]
    end = len(order)
    gaps: list[tuple[timedelta, int, int, int]] = []

    def add_gap(left: int, right: int) -> None:
        if right - left <= 1:
            return
        if left == -1:
            i, distance = 0, times[right] - times[0]
        elif right == end:
            i, distance = end - 1, times[-1] - times[left]
        else:
            start, stop = times[left], times[right]
            midpoint = start + (stop - start) // 2
            pivot = bisect_left(times, midpoint, left + 1, right)
            # Only the two neighbors of the midpoint can be farthest from both anchors.
            distance, i = max(
                (min(times[j] - start, stop - times[j]), j)
                for j in range(max(left + 1, pivot - 1), min(right, pivot + 1))
            )
        heappush(gaps, (-distance, i, left, right))

    left = -1
    for right, index in enumerate(order):
        if index in selected:
            add_gap(left, right)
            left = right
    add_gap(left, end)

    # A new sample splits only its own gap; other candidates are still valid.
    while len(selected) < count:
        _, i, left, right = heappop(gaps)
        selected.add(order[i])
        add_gap(left, i)
        add_gap(i, right)

"""Read-only queue snapshot helpers; counts describe workflow, not fraud."""

from collections import Counter


def queue_counts(rows):
    return dict(Counter(row[3] for row in rows))


def filter_queue(rows, *, status=None, case_query=""):
    query = case_query.strip().casefold()
    return tuple(
        row
        for row in rows
        if (status is None or row[3] == status) and (not query or query in row[0].casefold())
    )

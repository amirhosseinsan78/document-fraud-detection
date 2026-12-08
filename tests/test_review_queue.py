from euroid_forensics.domain.review_queue import filter_queue, queue_counts


def test_queue_filters_and_counts_do_not_change_snapshot():
    rows = (
        ("Case-A", "date", "KTP", "Pending review"),
        ("Case-B", "date", "KTP", "Approved"),
        ("Case-C", "date", "KTP", "Pending review"),
    )
    assert queue_counts(rows) == {"Pending review": 2, "Approved": 1}
    assert filter_queue(rows, case_query=" case-b ") == (rows[1],)
    assert filter_queue(rows, status="Pending review") == (rows[0], rows[2])
    assert filter_queue(rows, status="Approved", case_query="case-a") == ()
    assert filter_queue(rows) == rows
    assert queue_counts(()) == {}

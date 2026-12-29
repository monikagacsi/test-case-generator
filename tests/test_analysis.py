from datetime import date, timedelta, timezone

import pytest

from conftest import make_case
from testgen.analysis import analyse
from testgen.schema import Category, ReviewItem

TODAY = date(2026, 12, 28)  # a Monday


def item(created, status="pending", edited=False, category=Category.FUNCTIONAL):
    return ReviewItem(id="TC-001", status=status, manually_edited=edited, created_at=created,
                      test_case=make_case(category=category))


def run(items, period="8w", zone=timezone.utc):
    return analyse(items, period, today=TODAY, zone=zone)


def test_totals_split_reviewed_cases_correctly():
    totals = run([
        item("2026-12-28 09:00:00", "accepted"),
        item("2026-12-28 09:00:00", "accepted", edited=True),
        item("2026-12-28 09:00:00", "rejected"),
        item("2026-12-28 09:00:00", edited=True),
    ])["totals"]
    assert totals == {"created": 4, "accepted": 2, "accepted_as_written": 1,
                      "accepted_after_edit": 1, "edited": 2, "rejected": 1, "waiting": 1}


def test_weeks_start_on_monday_and_empty_weeks_are_shown():
    result = run([item("2026-12-27 23:00:00"), item("2026-12-28 00:00:00"),
                  item("2026-11-09 00:00:00"), item("2026-11-08 23:59:59")])
    assert [bar["start"] for bar in result["bars"]][0::7] == ["2026-11-09", "2026-12-28"]
    assert [bar["created"] for bar in result["bars"]] == [1, 0, 0, 0, 0, 0, 1, 1]
    assert result["totals"]["created"] == 3


def test_dates_are_counted_in_local_time():
    late_sunday = item("2026-12-27 23:30:00")
    assert run([late_sunday], zone=timezone(timedelta(hours=1)))["bars"][-1]["created"] == 1


def test_longer_ranges_use_months_then_years():
    items = [item("2026-01-15 10:00:00"), item("2025-12-31 10:00:00")]
    year = run(items, "12m")
    assert (year["unit"], len(year["bars"]), year["totals"]["created"]) == ("month", 12, 1)
    everything = run(items, "all")
    assert (len(everything["bars"]), everything["totals"]["created"]) == (13, 2)
    assert run([item("2023-05-01 10:00:00")], "all")["unit"] == "year"
    assert len(run([], "all")["bars"]) == 1


def test_bars_always_add_up_to_the_totals():
    items = [item(f"2026-{m:02d}-01 00:00:00", s) for m in range(1, 13)
             for s in ("accepted", "rejected", "pending")]
    for period in ("8w", "12m", "all"):
        result = run(items, period)
        for name, total in result["totals"].items():
            assert sum(bar[name] for bar in result["bars"]) == total
            assert sum(row[name] for row in result["types"]) == total


def test_most_corrected_needs_enough_reviews_to_be_fair():
    now = "2026-12-28 09:00:00"
    few = [item(now, "rejected", category=Category.EDGE)] * 4
    assert run(few)["most_corrected"] is None
    enough = few + [item(now, "accepted", category=Category.EDGE)] + [item(now, "accepted")] * 9
    assert run(enough)["most_corrected"] == {"type": "edge", "corrected": 4, "reviewed": 5}


def test_unknown_range_is_refused():
    with pytest.raises(ValueError):
        run([], "forever")

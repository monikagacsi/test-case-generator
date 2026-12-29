"""Numbers for the Analysis page, counted from the cases still in the library."""

from datetime import date, datetime, timedelta, timezone, tzinfo

from testgen.schema import Category, ReviewItem, Status

RANGES = ("8w", "12m", "all")


def _local_day(stamp: str, zone: tzinfo | None) -> date:
    moment = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
    return moment.astimezone(zone).date()


def _month(day: date, back: int = 0) -> date:
    index = day.year * 12 + day.month - 1 - back
    return date(index // 12, index % 12 + 1, 1)


def _periods(period: str, first: date, today: date) -> tuple[str, list[date]]:
    """Return the bar size and the first day of every bar, oldest first."""
    if period == "8w":
        monday = today - timedelta(days=today.weekday())
        return "week", [monday - timedelta(weeks=back) for back in range(7, -1, -1)]
    months = 11
    if period == "all":
        months = (today.year - first.year) * 12 + today.month - first.month
        if months > 23:
            return "year", [date(year, 1, 1) for year in range(first.year, today.year + 1)]
    return "month", [_month(today, back) for back in range(max(months, 0), -1, -1)]


def _count(items: list[ReviewItem]) -> dict[str, int]:
    accepted = [item for item in items if item.status == Status.ACCEPTED]
    edited = [item for item in items if item.manually_edited]
    return {
        "created": len(items),
        "accepted": len(accepted),
        "accepted_as_written": sum(not item.manually_edited for item in accepted),
        "accepted_after_edit": sum(item.manually_edited for item in accepted),
        "edited": len(edited),
        "rejected": sum(item.status == Status.REJECTED for item in items),
        "waiting": sum(item.status == Status.PENDING for item in items),
    }


def analyse(
    items: list[ReviewItem],
    period: str = "8w",
    *,
    today: date | None = None,
    zone: tzinfo | None = None,
) -> dict:
    if period not in RANGES:
        raise ValueError("Unknown time range.")
    today = today or datetime.now().date()
    dated = [(_local_day(item.created_at, zone), item) for item in items if item.created_at]
    first = min((day for day, _ in dated), default=today)
    unit, starts = _periods(period, first, today)
    dated = [(day, item) for day, item in dated if day >= starts[0]]
    chosen = [item for _, item in dated]

    bars = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else date.max
        bars.append(
            {"start": start.isoformat(), **_count([i for day, i in dated if start <= day < end])}
        )

    types = [
        {"type": category.value, **_count(of_type)}
        for category in Category
        if (of_type := [item for item in chosen if item.test_case.category == category])
    ]
    return {
        "range": period,
        "unit": unit,
        "totals": _count(chosen),
        "bars": bars,
        "types": types,
        "most_corrected": _most_corrected(types),
    }


def _most_corrected(types: list[dict]) -> dict | None:
    """The type people changed or rejected most, once enough were reviewed to say so."""
    candidates = []
    for row in types:
        reviewed = row["accepted"] + row["rejected"]
        corrected = row["accepted_after_edit"] + row["rejected"]
        if reviewed >= 5 and corrected:
            candidates.append((corrected / reviewed, corrected, reviewed, row["type"]))
    if not candidates:
        return None
    _, corrected, reviewed, name = max(candidates)
    return {"type": name, "corrected": corrected, "reviewed": reviewed}

"""Turn accepted test cases into files people can use elsewhere."""

import csv
import io
import json
from typing import Iterable

from testgen.schema import ReviewItem, Status, StoryGroup

CSV_FIELDS = [
    "Story", "ID", "Title", "Type", "Priority", "Preconditions", "Test data",
    "Action", "Expected behavior", "Requirement", "Request", "Edited by a person",
]
CSV_STEP_FIELDS = [*CSV_FIELDS[:7], "Step", *CSV_FIELDS[7:]]
Selection = list[tuple[StoryGroup, list[ReviewItem]]]


def accepted(items: list[ReviewItem]) -> list[ReviewItem]:
    return [item for item in items if item.status == Status.ACCEPTED]


def requirement(group: StoryGroup, item: ReviewItem) -> str:
    number = item.test_case.criterion
    return group.criteria[number - 1] if number and number <= len(group.criteria) else ""


def _request(item: ReviewItem) -> str:
    api = item.test_case.api
    return f"{api.method} {api.path}, expects {api.expected_status}" if api else ""


def _data_lines(item: ReviewItem) -> list[str]:
    return [
        f"{name}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}"
        for name, value in (item.test_case.test_data or {}).items()
    ]


def _safe_cell(value: object) -> object:
    """Stop a spreadsheet from running a cell as a formula."""
    if isinstance(value, str) and value.lstrip(" ")[:1] in ("=", "+", "-", "@", "\t", "\r", "\n"):
        return "'" + value
    return value


def _numbered(lines: list[str]) -> str:
    if len(lines) == 1:
        return lines[0]
    return "\n".join(f"{number}. {line}" for number, line in enumerate(lines, 1))


def _case_row(group: StoryGroup, item: ReviewItem) -> dict:
    case = item.test_case
    return {
        "Story": group.title,
        "ID": item.id,
        "Title": case.title,
        "Type": case.category.value,
        "Priority": case.priority.value,
        "Preconditions": "\n".join(case.preconditions),
        "Test data": "\n".join(_data_lines(item)),
        "Action": _numbered(case.steps),
        "Expected behavior": _numbered(case.expected_results),
        "Requirement": requirement(group, item),
        "Request": _request(item),
        "Edited by a person": "yes" if item.manually_edited else "no",
    }


def _write_csv(fields: list[str], rows: Iterable[dict]) -> str:
    """The BOM makes Excel read accents and quotes correctly."""
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        writer.writerow({name: _safe_cell(value) for name, value in row.items()})
    return "\ufeff" + output.getvalue()


def export_csv(selection: Selection) -> str:
    """One row per test case, for people."""
    return _write_csv(
        CSV_FIELDS, (_case_row(group, i) for group, items in selection for i in accepted(items))
    )


def export_csv_steps(selection: Selection) -> str:
    """One row per step, the layout many test management tools import."""
    return _write_csv(
        CSV_STEP_FIELDS,
        (
            {**_case_row(group, item), "Step": number, "Action": step, "Expected behavior": result}
            for group, items in selection
            for item in accepted(items)
            for number, (step, result) in enumerate(
                zip(item.test_case.steps, item.test_case.expected_results), 1
            )
        ),
    )


def export_json(selection: Selection) -> str:
    return json.dumps(
        [
            {
                "story": group.title,
                "requirements": group.criteria,
                "test_cases": [
                    {
                        "id": item.id,
                        "edited_by_a_person": item.manually_edited,
                        **item.test_case.model_dump(mode="json", exclude={"source_ref"}),
                    }
                    for item in accepted(items)
                ],
            }
            for group, items in selection
            if accepted(items)
        ],
        indent=2,
        ensure_ascii=False,
    )


def _md(value: str) -> str:
    for character in "\\`*_[]<>|#":
        value = value.replace(character, "\\" + character)
    return " ".join(value.split())


def _md_lines(value: str) -> str:
    return "<br>".join(_md(line) for line in value.splitlines())


def export_markdown(selection: Selection) -> str:
    lines = ["# Test cases", ""]
    for group, items in selection:
        chosen = accepted(items)
        if not chosen:
            continue
        lines += [f"## {_md(group.title)}", ""]
        for item in chosen:
            case = item.test_case
            lines += [
                f"### {item.id}: {_md(case.title)}",
                "",
                f"**Type:** {case.category.value}, **priority:** {case.priority.value}",
                "",
            ]
            if checks := requirement(group, item):
                lines += [f"**Checks:** {_md(checks)}", ""]
            if request := _request(item):
                lines += [f"**Request:** {_md(request)}", ""]
            for label, values in (
                ("Before you start", case.preconditions),
                ("Test data", _data_lines(item)),
            ):
                if values:
                    lines += [f"**{label}**", "", *(f"- {_md_lines(value)}" for value in values), ""]
            lines += ["| Step | Action | Expected behavior |", "| --- | --- | --- |"]
            lines += [
                f"| {number} | {_md(step)} | {_md(result)} |"
                for number, (step, result) in enumerate(zip(case.steps, case.expected_results), 1)
            ]
            lines.append("")
    if len(lines) == 2:
        lines += ["No accepted test cases.", ""]
    return "\n".join(lines)


EXPORTERS = {
    "csv": (export_csv, "text/csv; charset=utf-8"),
    "csv-steps": (export_csv_steps, "text/csv; charset=utf-8"),
    "md": (export_markdown, "text/markdown; charset=utf-8"),
    "json": (export_json, "application/json; charset=utf-8"),
}

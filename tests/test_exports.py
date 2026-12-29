import csv
import io
import json

import pytest

from conftest import make_case
from testgen.exports import CSV_FIELDS, export_csv, export_csv_steps, export_json, export_markdown
from testgen.schema import ApiDetails, ReviewItem, Status, StoryGroup

GROUP = StoryGroup(id="SG-1", title="Zoë's story", source_ref="US-01", created_at="",
                   criteria=["It locks", "It opens"])


def item(number, status=Status.ACCEPTED, edited=False, **changes):
    return ReviewItem(id=f"TC-{number:03d}", status=status, manually_edited=edited,
                      test_case=make_case(**{"criterion": 2, **changes}))


def rows(selection, export=export_csv):
    text = export(selection)
    assert text.startswith("\ufeff")
    return list(csv.DictReader(io.StringIO(text[1:])))


def test_csv_has_one_row_per_case_so_no_id_appears_twice():
    found = rows([(GROUP, [item(1), item(2, Status.REJECTED), item(3)])])
    assert [row["ID"] for row in found] == ["TC-001", "TC-003"]
    assert found[0]["Action"].splitlines()[1] == "2. Submit the form"
    assert found[0]["Expected behavior"].splitlines()[1] == "2. The dashboard is displayed"


def test_a_single_step_is_not_numbered():
    found = rows([(GROUP, [item(1, steps=["Log in"], expected_results=["The page opens"])])])
    assert (found[0]["Action"], found[0]["Expected behavior"]) == ("Log in", "The page opens")


def test_markdown_keeps_the_lines_of_test_data():
    text = export_markdown([(GROUP, [item(1, test_data={"file": "email,role\na@b.c,Admin"})])])
    assert "- file: email,role<br>a@b.c,Admin" in text


def test_csv_for_test_tools_has_one_row_per_step():
    found = rows([(GROUP, [item(1, edited=True)])], export_csv_steps)
    assert [row["Step"] for row in found] == ["1", "2"]
    assert found[1]["Action"] == "Submit the form"
    assert found[1]["Expected behavior"] == "The dashboard is displayed"
    assert found[0]["Story"] == "Zoë's story"
    assert found[0]["Requirement"] == "It opens"
    assert found[0]["Test data"] == "attempts: 5"
    assert found[0]["Edited by a person"] == "yes"


def test_only_accepted_cases_are_exported():
    mixed = [(GROUP, [item(1), item(2, Status.PENDING), item(3, Status.REJECTED)])]
    assert {row["ID"] for row in rows(mixed)} == {"TC-001"}
    assert [c["id"] for c in json.loads(export_json(mixed))[0]["test_cases"]] == ["TC-001"]
    assert "TC-002" not in export_markdown(mixed) and "TC-003" not in export_markdown(mixed)


@pytest.mark.parametrize("payload", ['=HYPERLINK("http://x")', "+1+1", "-2+3", "@SUM(A1)",
                                     "  =1+1", "\t=1", "\r=1"])
def test_spreadsheet_formulas_are_made_harmless(payload):
    group = GROUP.model_copy(update={"title": payload, "criteria": ["a", payload]})
    case = item(1, title=payload + " long", steps=[payload], expected_results=[payload + " long"],
                preconditions=[payload], test_data={payload: "x"})
    selection = [(group, [case])]
    for row in rows(selection) + rows(selection, export_csv_steps):
        for name in ("Story", "Title", "Action", "Expected behavior", "Preconditions",
                     "Test data", "Requirement"):
            assert row[name].startswith("'"), name


def test_markdown_shows_text_and_not_markup():
    text = export_markdown([(GROUP, [item(1, title="A | B <script> [x](y)", steps=["one\n# two"],
                                          expected_results=["It is | fine"])])])
    assert "A \\| B \\<script\\> \\[x\\](y)" in text
    assert "| 1 | one \\# two | It is \\| fine |" in text
    assert "**Checks:** It opens" in text


def test_api_request_is_included():
    api = ApiDetails(method="POST", path="/pets", expected_status=201)
    selection = [(GROUP, [item(1, api=api)])]
    assert rows(selection)[0]["Request"] == "POST /pets, expects 201"
    assert "POST /pets, expects 201" in export_markdown(selection)
    assert json.loads(export_json(selection))[0]["test_cases"][0]["api"]["expected_status"] == 201


def test_nothing_accepted():
    empty = [(GROUP, [item(1, Status.PENDING)])]
    assert json.loads(export_json(empty)) == []
    assert export_csv(empty)[1:].strip() == ",".join(CSV_FIELDS)
    assert "No accepted test cases." in export_markdown(empty)

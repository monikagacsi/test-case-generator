import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from conftest import make_case
from testgen.schema import Category, Status
from testgen.storage import BackupError, Store


def ids(store, group=None):
    return [item.id for item in store.cases(group)]


def test_cases_are_saved_with_every_field_and_a_date(store, group):
    first = store.cases(group)[0]
    assert first.id == "TC-001"
    assert first.test_case == make_case("First case")
    assert first.status == Status.PENDING
    assert first.created_at
    assert first.edited_at is first.reviewed_at is first.exported_at is None


def test_saved_cases_are_still_there_when_the_app_starts_again(store, group):
    assert ids(Store(store.path)) == ["TC-001", "TC-002"]


def test_ids_never_repeat_even_after_everything_is_erased_from_the_bin(store, group):
    store.delete_group(group)
    store.erase_group(group)
    other = store.create_group(title="New", source_ref="US-02")
    assert store.add_cases(other, [make_case()])[0].id == "TC-003"


def test_story_counts_follow_the_review(store, group):
    store.set_status("TC-001", Status.ACCEPTED)
    store.set_status("TC-002", Status.REJECTED)
    found = store.group(group)
    assert (found.case_count, found.accepted_count, found.pending_count, found.rejected_count) == (
        2, 1, 0, 1,
    )
    assert found.unexported_count == 1


def test_editing_marks_the_case_and_sends_it_back_to_review(store, group):
    store.set_status("TC-001", Status.ACCEPTED)
    store.mark_exported(["TC-001"])
    edited = store.edit_case("TC-001", make_case("A better title"))
    assert edited.test_case.title == "A better title"
    assert edited.status == Status.PENDING
    assert edited.manually_edited and edited.edited_at
    assert edited.exported_at is None


def test_saving_without_changes_is_not_an_edit(store, group):
    store.set_status("TC-001", Status.ACCEPTED)
    unchanged = store.edit_case("TC-001", make_case("First case"))
    assert unchanged.status == Status.ACCEPTED
    assert not unchanged.manually_edited


def test_undo_steps_back_through_every_change(store, group):
    store.edit_case("TC-001", make_case("Changed title"))
    store.set_status("TC-001", Status.ACCEPTED)
    assert store.undo("TC-001").status == Status.PENDING
    original = store.undo("TC-001")
    assert original.test_case.title == "First case"
    assert not original.manually_edited
    with pytest.raises(ValueError, match="nothing to undo"):
        store.undo("TC-001")


def test_undo_brings_back_a_deleted_case(store, group):
    store.delete_case("TC-001")
    assert ids(store) == ["TC-002"]
    store.undo("TC-001")
    assert ids(store) == ["TC-001", "TC-002"]


def test_requirement_can_be_corrected_without_reviewing_again(store, group):
    store.set_status("TC-001", Status.ACCEPTED)
    changed = store.set_criterion("TC-001", 3)
    assert changed.test_case.criterion == 3
    assert changed.status == Status.ACCEPTED
    assert not changed.manually_edited
    assert store.set_criterion("TC-001", None).test_case.criterion is None
    with pytest.raises(ValueError):
        store.set_criterion("TC-001", 4)


def test_deleted_story_leaves_the_library_and_can_come_back(store, group):
    store.delete_group(group)
    assert store.groups() == [] and store.cases() == []
    assert [g.id for g in store.groups(deleted=True)] == [group]
    store.restore_group(group)
    assert ids(store, group) == ["TC-001", "TC-002"]


def test_only_things_the_user_deleted_expire_and_only_after_30_days(store, group):
    keep = store.create_group(title="Keep", source_ref="US-02")
    store.add_cases(keep, [make_case("Kept on purpose"), make_case("Removed on purpose")])
    store.delete_group(group)
    store.delete_case("TC-004")
    now = datetime.now(timezone.utc)
    assert store.erase_expired(now + timedelta(days=29)) == 0
    assert store.erase_expired(now + timedelta(days=31)) > 0
    assert store.groups(deleted=True) == [] and store.deleted_cases() == []
    assert ids(store) == ["TC-003"]
    assert store.erase_expired(now + timedelta(days=5000)) == 0


def test_only_deleted_items_can_be_erased(store, group):
    for erase, name in ((store.erase_group, group), (store.erase_case, "TC-001")):
        with pytest.raises(KeyError):
            erase(name)
    assert len(ids(store)) == 2


def test_erase_everything_leaves_no_text_in_the_file(store, group):
    store.backup()
    store._copy_to_backups("before-restore")
    store.erase_everything()
    assert store.groups() == [] and store.get_meta("last_backup_at") is None
    assert not store.backup_folder.exists()
    assert b"wrong passwords" not in store.path.read_bytes()


def test_flags_follow_edits_deletes_and_undo(store, group):
    store.add_cases(group, [make_case("First case")])
    copy = lambda: next(i for i in store.cases(group) if i.id == "TC-003")
    assert "duplicate of TC-001" in copy().flags[0]
    store.delete_case("TC-001")
    assert copy().flags == []
    store.undo("TC-001")
    assert copy().flags
    store.edit_case("TC-001", make_case("Nothing alike", steps=["Go home"],
                                        expected_results=["The home page opens"]))
    assert copy().flags == []


@pytest.mark.parametrize("name", ["TC-999", "TC-", "1", "TC-1 OR 1=1", "TC-²"])
def test_unknown_cases_are_reported(store, group, name):
    with pytest.raises(KeyError):
        store.set_status(name, Status.ACCEPTED)


def test_renaming_a_story(store, group):
    store.rename_group(group, "  Account   lockout ")
    assert store.group(group).title == "Account lockout"
    for bad in ("   ", "x" * 201):
        with pytest.raises(ValueError):
            store.rename_group(group, bad)


# Backups


def test_backup_restores_everything_and_sets_the_current_data_aside(store, group):
    store.set_status("TC-001", Status.ACCEPTED)
    content = store.backup()
    assert store.get_meta("last_backup_at")
    store.delete_group(group)
    store.restore_backup(content)
    assert store.cases(group)[0].status == Status.ACCEPTED
    assert len(list(store.backup_folder.glob("before-restore-*.sqlite3"))) == 1


def _database(tmp_path, *statements) -> bytes:
    path = tmp_path / "other.sqlite3"
    with closing(sqlite3.connect(path)) as connection:
        for statement in statements:
            connection.execute(statement)
        connection.commit()
    return path.read_bytes()


def test_other_files_are_refused_and_change_nothing(store, group, tmp_path):
    good = store.backup()
    bad = [
        b"", b"hello", b"SQLite format 3\x00broken", good[: len(good) // 2],
        _database(tmp_path, "CREATE TABLE notes (text TEXT)"),
    ]
    for content in bad:
        with pytest.raises(BackupError):
            store.restore_backup(content)
    assert ids(store) == ["TC-001", "TC-002"]


def test_backup_with_a_hidden_trigger_is_refused(store, group, tmp_path):
    path = tmp_path / "evil.sqlite3"
    path.write_bytes(store.backup())
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "CREATE TRIGGER t AFTER INSERT ON history BEGIN DELETE FROM review_items; END"
        )
        connection.commit()
    with pytest.raises(BackupError):
        store.restore_backup(path.read_bytes())


# Upgrading a database made by the first version of the app

CASE = make_case("Kept from before").model_dump_json(exclude={"criterion"})


def _old_database(path, *, grouped: bool):
    with closing(sqlite3.connect(path)) as connection:
        extra = (
            ", manually_edited INTEGER NOT NULL DEFAULT 0, story_group_id TEXT" if grouped else ""
        )
        connection.execute(
            "CREATE TABLE review_items (database_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "status TEXT NOT NULL, category TEXT NOT NULL, source_ref TEXT NOT NULL, "
            f"test_case_json TEXT NOT NULL, flags_json TEXT NOT NULL{extra})"
        )
        rows = [("accepted", "functional", "US-01"), ("edited", "negative", "US-01"),
                ("pending", "api", "API GET /pets"), ("pending", "api", "API POST /pets")]
        for status, category, source in rows:
            connection.execute(
                "INSERT INTO review_items (status, category, source_ref, test_case_json, "
                "flags_json) VALUES (?, ?, ?, ?, '[]')", (status, category, source, CASE),
            )
        if grouped:
            connection.execute(
                "CREATE TABLE story_groups (id TEXT PRIMARY KEY, title TEXT NOT NULL, source_ref "
                "TEXT NOT NULL, story_text TEXT NOT NULL DEFAULT '', domain TEXT NOT NULL "
                "DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
            connection.execute(
                "INSERT INTO story_groups VALUES ('SG-1', 'Login', 'US-01', "
                "'Story\nAcceptance Criteria:\n- It locks\n- It opens', '', '2026-10-07 22:17:19')"
            )
            connection.execute(
                "UPDATE review_items SET story_group_id = 'SG-1' WHERE category != 'api'"
            )
        connection.commit()


@pytest.mark.parametrize("grouped", [False, True])
def test_old_database_opens_with_every_case_intact(tmp_path, grouped):
    path = tmp_path / "old.sqlite3"
    _old_database(path, grouped=grouped)
    store = Store(path)
    cases = store.cases()
    assert [c.id for c in cases] == ["TC-001", "TC-002", "TC-003", "TC-004"]
    assert [c.status.value for c in cases] == ["accepted", "pending", "pending", "pending"]
    assert cases[1].manually_edited
    assert all(c.test_case.title == "Kept from before" and c.created_at for c in cases)
    titles = {g.title: g for g in store.groups()}
    assert titles["Earlier API cases"].case_count == 2
    assert titles["Earlier API cases"].kind == "api"
    if grouped:
        assert titles["Login"].criteria == ["It locks", "It opens"]
        assert cases[0].created_at == "2026-10-07 22:17:19"


def test_a_copy_is_kept_before_upgrading_and_only_once(tmp_path):
    path = tmp_path / "old.sqlite3"
    _old_database(path, grouped=True)
    before = path.read_bytes()
    store = Store(path)
    Store(path)
    copies = list(store.backup_folder.glob("before-upgrade-*.sqlite3"))
    assert len(copies) == 1
    with closing(sqlite3.connect(copies[0])) as copy, closing(sqlite3.connect(":memory:")) as old:
        old.deserialize(before)
        query = "SELECT * FROM review_items"
        assert copy.execute(query).fetchall() == old.execute(query).fetchall()


def test_data_from_a_newer_version_is_left_alone(store):
    with closing(sqlite3.connect(store.path)) as connection:
        connection.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="newer version"):
        Store(store.path)


def test_category_change_is_saved(store, group):
    store.edit_case("TC-001", make_case("First case", category=Category.EDGE))
    assert store.case("TC-001").test_case.category == Category.EDGE

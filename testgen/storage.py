"""Everything the app remembers, in one SQLite file on this computer."""

import json
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator
from uuid import uuid4

from testgen.schema import ReviewItem, Status, StoryGroup, TestCase
from testgen.validation import refresh_flags

DEFAULT_DATABASE_PATH = Path("output/review_queue.sqlite3")
SCHEMA_VERSION = 2
TRASH_DAYS = 30
MAX_GROUP_TITLE_CHARS = 200
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

_TABLES = """
CREATE TABLE IF NOT EXISTS story_groups (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    story_text TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS review_items (
    database_id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL,
    category TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    test_case_json TEXT NOT NULL,
    flags_json TEXT NOT NULL,
    manually_edited INTEGER NOT NULL DEFAULT 0,
    story_group_id TEXT REFERENCES story_groups(id)
);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    database_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    at TEXT NOT NULL,
    before_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_NEW_COLUMNS = {
    "story_groups": {
        "kind": "TEXT NOT NULL DEFAULT 'story'",
        "origin": "TEXT NOT NULL DEFAULT ''",
        "model": "TEXT NOT NULL DEFAULT ''",
        "criteria_json": "TEXT NOT NULL DEFAULT '[]'",
        "exported_at": "TEXT",
        "deleted_at": "TEXT",
    },
    "review_items": {
        "manually_edited": "INTEGER NOT NULL DEFAULT 0",
        "story_group_id": "TEXT REFERENCES story_groups(id)",
        "created_at": "TEXT",
        "edited_at": "TEXT",
        "reviewed_at": "TEXT",
        "exported_at": "TEXT",
        "deleted_at": "TEXT",
    },
}
# What a change can alter on a case, and so what undo has to put back.
_UNDO_COLUMNS = (
    "status", "category", "test_case_json", "manually_edited",
    "edited_at", "reviewed_at", "exported_at", "deleted_at",
)


class BackupError(ValueError):
    """The chosen file is not a backup this app can restore."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime(_TIME_FORMAT)


def _item_id(database_id: int) -> str:
    return f"TC-{database_id:03d}"


def _database_id(item_id: str) -> int:
    match = re.fullmatch(r"TC-(\d{1,15})", item_id, re.ASCII)
    if not match:
        raise KeyError(f"No test case found with ID {item_id!r}")
    return int(match.group(1))


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def _item_from_row(row: sqlite3.Row) -> ReviewItem:
    return ReviewItem(
        id=_item_id(row["database_id"]),
        status=row["status"],
        manually_edited=bool(row["manually_edited"]),
        group_id=row["story_group_id"],
        test_case=json.loads(row["test_case_json"]),
        flags=json.loads(row["flags_json"]),
        created_at=row["created_at"],
        edited_at=row["edited_at"],
        reviewed_at=row["reviewed_at"],
        exported_at=row["exported_at"],
    )


class Store:
    def __init__(self, path: str | Path = DEFAULT_DATABASE_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._upgrade()

    @property
    def backup_folder(self) -> Path:
        return self.path.parent / "backups"

    # Connections and upgrades

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=15)) as connection:
            connection.row_factory = sqlite3.Row
            with connection:
                yield connection

    def _upgrade(self) -> None:
        with closing(sqlite3.connect(self.path)) as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            has_cases = "database_id" in _columns(connection, "review_items")
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                "Your saved test cases were made by a newer version of this app. "
                "Update the app to open them."
            )
        if version == SCHEMA_VERSION:
            return
        if has_cases:
            self._copy_to_backups("before-upgrade")
        with self._open() as connection:
            self._migrate(connection)

    def _copy_to_backups(self, reason: str) -> Path:
        self.backup_folder.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self.backup_folder / f"{reason}-{stamp}-{uuid4().hex[:4]}.sqlite3"
        with closing(sqlite3.connect(self.path)) as source:
            with closing(sqlite3.connect(target)) as copy:
                source.backup(copy)
        return target

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        from testgen.ingest import extract_criteria

        for statement in _TABLES.split(";"):
            connection.execute(statement)
        for table, columns in _NEW_COLUMNS.items():
            existing = _columns(connection, table)
            for name, definition in columns.items():
                if name not in existing:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
        connection.execute(
            "UPDATE review_items SET status = 'pending', manually_edited = 1 "
            "WHERE status = 'edited'"
        )
        for row in connection.execute(
            "SELECT DISTINCT source_ref, category = 'api' AS is_api FROM review_items "
            "WHERE story_group_id IS NULL"
        ).fetchall():
            is_api = bool(row["is_api"])
            group_id = "SG-earlier-api" if is_api else f"SG-{uuid4().hex}"
            connection.execute(
                "INSERT OR IGNORE INTO story_groups (id, title, source_ref, kind) "
                "VALUES (?, ?, ?, ?)",
                (
                    group_id,
                    "Earlier API cases" if is_api else row["source_ref"],
                    row["source_ref"],
                    "api" if is_api else "story",
                ),
            )
            connection.execute(
                "UPDATE review_items SET story_group_id = ? "
                "WHERE story_group_id IS NULL AND source_ref = ? AND (category = 'api') = ?",
                (group_id, row["source_ref"], is_api),
            )
        connection.execute(
            "UPDATE review_items SET created_at = COALESCE((SELECT created_at FROM "
            "story_groups WHERE id = story_group_id), CURRENT_TIMESTAMP) "
            "WHERE created_at IS NULL"
        )
        for row in connection.execute("SELECT id, story_text, kind FROM story_groups").fetchall():
            if row["kind"] == "story":
                connection.execute(
                    "UPDATE story_groups SET criteria_json = ? WHERE id = ?",
                    (json.dumps(extract_criteria(row["story_text"])), row["id"]),
                )
            Store._refresh_flags(connection, row["id"])
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    # Small remembered facts, such as the last backup date

    def get_meta(self, key: str) -> str | None:
        with self._open() as connection:
            row = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._open() as connection:
            connection.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    # Stories

    def create_group(
        self,
        *,
        title: str,
        source_ref: str,
        story_text: str = "",
        domain: str = "",
        kind: str = "story",
        origin: str = "",
        model: str = "",
        criteria: list[str] | None = None,
    ) -> str:
        group_id = f"SG-{uuid4().hex}"
        with self._open() as connection:
            connection.execute(
                "INSERT INTO story_groups (id, title, source_ref, story_text, domain, kind, "
                "origin, model, criteria_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (group_id, title, source_ref, story_text, domain, kind, origin, model,
                 json.dumps(criteria or []), _now()),
            )
        return group_id

    def groups(self, *, deleted: bool = False) -> list[StoryGroup]:
        with self._open() as connection:
            rows = connection.execute(
                f"""
                SELECT g.*, COUNT(i.database_id) AS case_count,
                    COALESCE(SUM(i.status = 'accepted'), 0) AS accepted_count,
                    COALESCE(SUM(i.status = 'pending'), 0) AS pending_count,
                    COALESCE(SUM(i.status = 'rejected'), 0) AS rejected_count,
                    COALESCE(SUM(i.manually_edited), 0) AS manually_edited_count,
                    COALESCE(SUM(i.status = 'accepted' AND i.exported_at IS NULL), 0)
                        AS unexported_count
                FROM story_groups g
                LEFT JOIN review_items i
                    ON i.story_group_id = g.id AND i.deleted_at IS NULL
                WHERE g.deleted_at IS {'NOT NULL' if deleted else 'NULL'}
                GROUP BY g.id ORDER BY g.created_at DESC, g.rowid DESC
                """
            ).fetchall()
        return [
            StoryGroup(**{**dict(row), "criteria": json.loads(row["criteria_json"])})
            for row in rows
        ]

    def group(self, group_id: str) -> StoryGroup:
        for group in self.groups():
            if group.id == group_id:
                return group
        raise KeyError(f"No story found with ID {group_id!r}")

    def rename_group(self, group_id: str, title: str) -> None:
        title = " ".join(title.split())
        if not title:
            raise ValueError("A story needs a name.")
        if len(title) > MAX_GROUP_TITLE_CHARS:
            raise ValueError(f"Keep the name under {MAX_GROUP_TITLE_CHARS} characters.")
        self._change_group(group_id, "title = ?", (title,))

    def delete_group(self, group_id: str) -> None:
        """Move a story and its cases to Recently deleted."""
        self._change_group(group_id, "deleted_at = ?", (_now(),))

    def restore_group(self, group_id: str) -> None:
        self._change_group(group_id, "deleted_at = NULL", (), deleted=True)

    def _change_group(self, group_id: str, change: str, values: tuple, deleted=False) -> None:
        with self._open() as connection:
            changed = connection.execute(
                f"UPDATE story_groups SET {change} WHERE id = ? "
                f"AND deleted_at IS {'NOT NULL' if deleted else 'NULL'}",
                (*values, group_id),
            )
            if not changed.rowcount:
                raise KeyError(f"No story found with ID {group_id!r}")

    # Test cases

    def add_cases(self, group_id: str, cases: list[TestCase]) -> list[ReviewItem]:
        with self._open() as connection:
            if not connection.execute(
                "SELECT 1 FROM story_groups WHERE id = ?", (group_id,)
            ).fetchone():
                raise KeyError(f"No story found with ID {group_id!r}")
            now = _now()
            ids = [
                connection.execute(
                    "INSERT INTO review_items (status, category, source_ref, test_case_json, "
                    "flags_json, story_group_id, created_at) VALUES (?, ?, ?, ?, '[]', ?, ?)",
                    (Status.PENDING.value, case.category.value, case.source_ref,
                     case.model_dump_json(), group_id, now),
                ).lastrowid
                for case in cases
            ]
            self._refresh_flags(connection, group_id)
        wanted = {_item_id(i) for i in ids if i is not None}
        return [item for item in self.cases(group_id) if item.id in wanted]

    def cases(self, group_id: str | None = None) -> list[ReviewItem]:
        """List cases that are not deleted, for one story or for all of them."""
        query = (
            "SELECT i.* FROM review_items i JOIN story_groups g ON g.id = i.story_group_id "
            "WHERE i.deleted_at IS NULL AND g.deleted_at IS NULL"
        )
        values: tuple = ()
        if group_id is not None:
            query += " AND g.id = ?"
            values = (group_id,)
        with self._open() as connection:
            rows = connection.execute(query + " ORDER BY i.database_id", values).fetchall()
        return [_item_from_row(row) for row in rows]

    def case(self, item_id: str) -> ReviewItem:
        with self._open() as connection:
            return _item_from_row(self._row(connection, item_id))

    def set_status(self, item_id: str, status: Status) -> ReviewItem:
        reviewed = None if status == Status.PENDING else _now()
        return self._change_case(
            item_id, status.value, {"status": status.value, "reviewed_at": reviewed}
        )

    def edit_case(self, item_id: str, case: TestCase) -> ReviewItem:
        """Save an edit. An edited case goes back to review and needs exporting again."""
        current = self.case(item_id)
        case = case.model_copy(update={"source_ref": current.test_case.source_ref})
        if case == current.test_case:
            return current
        return self._change_case(
            item_id,
            "edited",
            {
                "status": Status.PENDING.value,
                "category": case.category.value,
                "test_case_json": case.model_dump_json(),
                "manually_edited": 1,
                "edited_at": _now(),
                "reviewed_at": None,
                "exported_at": None,
            },
        )

    def set_criterion(self, item_id: str, criterion: int | None) -> ReviewItem:
        """Correct which requirement a case checks. The test itself is unchanged."""
        current = self.case(item_id)
        criteria = self.group(current.group_id or "").criteria
        if criterion is not None and not 1 <= criterion <= len(criteria):
            raise ValueError("That requirement isn't part of this story.")
        case = current.test_case.model_copy(update={"criterion": criterion})
        return self._change_case(
            item_id, "requirement", {"test_case_json": case.model_dump_json()}
        )

    def delete_case(self, item_id: str) -> None:
        """Move one case to Recently deleted."""
        self._change_case(item_id, "deleted", {"deleted_at": _now()})

    def restore_case(self, item_id: str) -> ReviewItem:
        return self._change_case(item_id, "restored", {"deleted_at": None}, deleted=True)

    def undo(self, item_id: str) -> ReviewItem:
        """Reverse the most recent change to a case."""
        with self._open() as connection:
            row = self._row(connection, item_id, deleted=None)
            last = connection.execute(
                "SELECT * FROM history WHERE database_id = ? ORDER BY id DESC LIMIT 1",
                (row["database_id"],),
            ).fetchone()
            if last is None:
                raise ValueError("There is nothing to undo for this test case.")
            self._write(connection, row, json.loads(last["before_json"]))
            connection.execute("DELETE FROM history WHERE id = ?", (last["id"],))
        return self.case(item_id)

    def _row(self, connection, item_id: str, deleted: bool | None = False) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM review_items WHERE database_id = ?", (_database_id(item_id),)
        ).fetchone()
        if row is None or (deleted is not None and bool(row["deleted_at"]) != deleted):
            raise KeyError(f"No test case found with ID {item_id!r}")
        return row

    def _change_case(self, item_id, action, changes: dict, deleted=False) -> ReviewItem:
        with self._open() as connection:
            row = self._row(connection, item_id, deleted)
            connection.execute(
                "INSERT INTO history (database_id, action, at, before_json) VALUES (?, ?, ?, ?)",
                (row["database_id"], action, _now(),
                 json.dumps({name: row[name] for name in _UNDO_COLUMNS})),
            )
            self._write(connection, row, changes)
            return _item_from_row(self._row(connection, item_id, deleted=None))

    @classmethod
    def _write(cls, connection, row: sqlite3.Row, changes: dict) -> None:
        assignments = ", ".join(f"{name} = ?" for name in changes)
        connection.execute(
            f"UPDATE review_items SET {assignments} WHERE database_id = ?",
            (*changes.values(), row["database_id"]),
        )
        cls._refresh_flags(connection, row["story_group_id"])

    @staticmethod
    def _refresh_flags(connection: sqlite3.Connection, group_id: str) -> None:
        rows = connection.execute(
            "SELECT * FROM review_items WHERE story_group_id = ? AND deleted_at IS NULL "
            "ORDER BY database_id",
            (group_id,),
        ).fetchall()
        connection.executemany(
            "UPDATE review_items SET flags_json = ? WHERE database_id = ?",
            [
                (json.dumps(item.flags), _database_id(item.id))
                for item in refresh_flags([_item_from_row(row) for row in rows])
            ],
        )

    def mark_exported(self, item_ids: list[str]) -> None:
        now = _now()
        with self._open() as connection:
            ids = [(now, _database_id(item_id)) for item_id in item_ids]
            connection.executemany(
                "UPDATE review_items SET exported_at = ? WHERE database_id = ?", ids
            )
            connection.executemany(
                "UPDATE story_groups SET exported_at = ? WHERE id = "
                "(SELECT story_group_id FROM review_items WHERE database_id = ?)",
                ids,
            )

    # Recently deleted

    def deleted_cases(self) -> list[tuple[ReviewItem, str, str]]:
        """List deleted cases whose story still exists, with its title and the date."""
        with self._open() as connection:
            rows = connection.execute(
                "SELECT i.*, g.title AS group_title FROM review_items i "
                "JOIN story_groups g ON g.id = i.story_group_id "
                "WHERE i.deleted_at IS NOT NULL AND g.deleted_at IS NULL "
                "ORDER BY i.deleted_at DESC, i.database_id DESC"
            ).fetchall()
        return [(_item_from_row(row), row["group_title"], row["deleted_at"]) for row in rows]

    def erase_group(self, group_id: str) -> None:
        self._erase("id = ? AND deleted_at IS NOT NULL", (group_id,), "0", ())

    def erase_case(self, item_id: str) -> None:
        self._erase(
            "0", (), "database_id = ? AND deleted_at IS NOT NULL", (_database_id(item_id),)
        )

    def erase_expired(self, now: datetime | None = None) -> int:
        """Erase what the user deleted more than 30 days ago. Nothing else ever expires."""
        limit = (now or datetime.now(timezone.utc)) - timedelta(days=TRASH_DAYS)
        old = "deleted_at IS NOT NULL AND deleted_at < ?"
        value = (limit.strftime(_TIME_FORMAT),)
        return self._erase(old, value, old, value, required=False)

    def _erase(self, groups, group_values, cases, case_values, required=True) -> int:
        with self._open() as connection:
            connection.execute("PRAGMA secure_delete = ON")
            erased = connection.execute(
                f"DELETE FROM review_items WHERE ({cases}) OR story_group_id IN "
                f"(SELECT id FROM story_groups WHERE {groups})",
                (*case_values, *group_values),
            ).rowcount
            erased += connection.execute(
                f"DELETE FROM story_groups WHERE {groups}", group_values
            ).rowcount
            if required and not erased:
                raise KeyError("That item is not in Recently deleted.")
            connection.execute(
                "DELETE FROM history WHERE database_id NOT IN "
                "(SELECT database_id FROM review_items)"
            )
        return erased

    def erase_everything(self) -> None:
        """Erase every story, case and automatic backup. API keys are kept elsewhere."""
        with self._open() as connection:
            connection.execute("PRAGMA secure_delete = ON")
            for table in ("history", "review_items", "story_groups", "meta"):
                connection.execute(f"DELETE FROM {table}")
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("VACUUM")
        shutil.rmtree(self.backup_folder, ignore_errors=True)

    # Backups

    def backup(self) -> bytes:
        self.set_meta("last_backup_at", _now())
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "backup.sqlite3"
            with closing(sqlite3.connect(self.path)) as source:
                with closing(sqlite3.connect(target)) as copy:
                    source.backup(copy)
            return target.read_bytes()

    def restore_backup(self, content: bytes) -> None:
        """Replace everything with a backup, after setting the current data aside."""
        if not content.startswith(b"SQLite format 3\x00"):
            raise BackupError("That file isn't a backup from this app.")
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder) / "restore.sqlite3"
            candidate.write_bytes(content)
            try:
                with closing(sqlite3.connect(candidate)) as connection:
                    connection.execute("PRAGMA trusted_schema = OFF")
                    kinds = {row[0] for row in connection.execute("SELECT type FROM sqlite_master")}
                    healthy = connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                    ours = "test_case_json" in _columns(connection, "review_items")
                if not healthy or not ours or kinds & {"trigger", "view"}:
                    raise BackupError("That file isn't a backup from this app, or it is damaged.")
                restored = Store(candidate)
                restored.groups()
                restored.cases()
            except BackupError:
                raise
            except (sqlite3.Error, ValueError, KeyError, RuntimeError) as error:
                raise BackupError(
                    "That backup is damaged or was made by a newer version of this app."
                ) from error
            self._copy_to_backups("before-restore")
            with closing(sqlite3.connect(candidate)) as source:
                with closing(sqlite3.connect(self.path)) as target:
                    source.backup(target)

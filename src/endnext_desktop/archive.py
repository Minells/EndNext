"""Private, independently restorable SQLite snapshots of the desktop archive."""

import hashlib
import re
import sqlite3
from contextlib import closing, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from endnext.inputs import InputError, decode_json

from . import recent

DATABASE = "projects.sqlite3"
_ID = re.compile(r"[a-f0-9]{32}")
_TABLES = {
    "projects": ["id", "changed", "payload", "contract"],
    "runs": ["id", "project", "started", "state", "payload", "evidence", "observation"],
    "revisions": ["project", "digest", "extension", "document"],
    "recent_findings": [
        "project",
        "context",
        "check_id",
        "field",
        "constraint_id",
        "operation",
        "verdict",
        "changed_run",
        "verified_run",
        "changed_order",
    ],
}


def _validate(db: sqlite3.Connection) -> int:
    db.execute("PRAGMA trusted_schema = OFF")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (1, 2, 3):
        raise InputError("Choose an EndNext archive version 1, 2, or 3.")
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise InputError("The archive failed its SQLite integrity check.")
    tables = set(
        db.execute("SELECT name, type FROM sqlite_schema WHERE type != 'index'")
    )
    expected = {"projects", "runs", "revisions"}
    if version >= 2:
        expected.add("recent_findings")
    if tables != {(name, "table") for name in expected}:
        raise InputError("The archive does not have the expected EndNext tables.")
    for name in expected:
        # Version 2's finding cache is rebuilt from evidence during migration.
        if name == "recent_findings" and version == 2:
            continue
        if [row[1] for row in db.execute(f"PRAGMA table_info({name})")] != _TABLES[
            name
        ]:
            raise InputError("The archive has unexpected EndNext table columns.")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise InputError("The archive contains broken references.")
    if (
        db.execute(
            "SELECT id FROM runs WHERE project IS NULL "
            "OR project NOT IN (SELECT id FROM projects) LIMIT 1"
        ).fetchone()
        is not None
    ):
        raise InputError("The archive contains a run without a project.")
    for identifier, payload, contract in db.execute(
        "SELECT id,payload,contract FROM projects"
    ):
        project = decode_json(payload.encode(), "archive project")
        digest = hashlib.sha256(contract).hexdigest()
        if (
            not _ID.fullmatch(identifier)
            or project.get("id") != identifier
            or project.get("digest") != digest
        ):
            raise InputError(
                "An archived project has invalid identity or contract metadata."
            )
        revision = db.execute(
            "SELECT document FROM revisions WHERE project=? AND digest=?",
            (identifier, digest),
        ).fetchone()
        if revision is None or revision[0] != contract:
            raise InputError("An archived project has no matching contract revision.")
        baseline = project.get("baseline")
        if (
            baseline
            and db.execute(
                "SELECT 1 FROM runs WHERE project=? AND id=? AND evidence IS NOT NULL",
                (identifier, baseline),
            ).fetchone()
            is None
        ):
            raise InputError("An archived project has an unavailable baseline.")
        cases, fixtures = project.get("cases"), project.get("fixtures")
        if (
            not isinstance(cases, dict)
            or not isinstance(fixtures, dict)
            or any(
                not isinstance(case, dict)
                or case.get("fixture") is not None
                and (
                    not isinstance(case["fixture"], str)
                    or case["fixture"] not in fixtures
                )
                for case in cases.values()
            )
        ):
            raise InputError("An archived case refers to an unavailable fixture.")
    for digest, extension, contract in db.execute(
        "SELECT digest,extension,document FROM revisions"
    ):
        if (
            extension not in {"json", "yaml"}
            or hashlib.sha256(contract).hexdigest() != digest
        ):
            raise InputError(
                "The archive contains a contract revision with an invalid digest."
            )
    for identifier, payload in db.execute("SELECT id,payload FROM runs"):
        if not _ID.fullmatch(identifier):
            raise InputError("The archive contains an invalid run identity.")
        decode_json(payload.encode(), "archive run")
    return int(version)


def _publish(source: sqlite3.Connection, destination: Path, *, restoring: bool) -> None:
    try:
        # Reserve a fresh directory before writing the database and retain its private mode.
        destination.mkdir(mode=0o700)
    except OSError:
        raise InputError(
            "Choose a new archive directory inside an existing writable folder."
        ) from None
    published = False
    try:
        with TemporaryDirectory(dir=destination) as folder:
            staging = Path(folder) / DATABASE
            with closing(sqlite3.connect(staging)) as copy:
                source.backup(copy)
                version = _validate(copy)
                if restoring:
                    copy.execute("PRAGMA foreign_keys = ON")
                    if version < 3:
                        recent.migrate(copy, version)
                    with copy:
                        copy.execute(
                            "UPDATE runs SET state='interrupted' WHERE state IN ('running','cancelling')"
                        )
                    _validate(copy)
                copy.execute("PRAGMA journal_mode = DELETE")
            staging.chmod(0o600)
            staging.replace(destination / DATABASE)
            published = True
    except InputError:
        raise
    except (
        OSError,
        sqlite3.Error,
        OverflowError,
        TypeError,
        AttributeError,
        ValueError,
    ):
        raise InputError(
            "The archive could not be copied or validated. Check the source and destination."
        ) from None
    finally:
        if not published:
            with suppress(OSError):
                destination.rmdir()


def _destination(path: str, active: Path) -> Path:
    destination = Path(path)
    if not destination.is_absolute() or destination.resolve().is_relative_to(
        active.resolve()
    ):
        raise InputError(
            "Choose a new absolute archive directory outside the open workspace."
        )
    return destination


def backup(db: sqlite3.Connection, path: str, active: Path) -> None:
    _publish(db, _destination(path, active), restoring=False)


def restore(source: str, path: str, active: Path) -> None:
    archive = Path(source)
    if not archive.is_absolute():
        raise InputError("Enter the absolute path of a saved archive directory.")
    database = archive / DATABASE
    # A backup is one private database. Reading a running archive could miss a pending journal.
    try:
        if any(
            database.with_name(DATABASE + suffix).stat().st_size
            for suffix in ("-wal", "-journal")
            if database.with_name(DATABASE + suffix).exists()
        ):
            raise InputError(
                "Create a consistent backup of the source archive before restoring it."
            )
        with closing(
            sqlite3.connect(
                database.resolve().as_uri() + "?mode=ro&immutable=1", uri=True
            )
        ) as db:
            _publish(db, _destination(path, active), restoring=True)
    except (OSError, sqlite3.Error):
        raise InputError("Choose a readable EndNext backup directory.") from None

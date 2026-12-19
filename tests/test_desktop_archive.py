import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
from test_check import CONTRACT, FAIL, PASS, run_cli

from endnext.inputs import InputError
from endnext_desktop import archive
from endnext_desktop.workspace import Workspace

pytestmark = pytest.mark.skipif(
    os.name != "posix", reason="POSIX desktop archive checks"
)


def _archive_with_evidence(store):
    project = store.dispatch("/api/connect", {"document": CONTRACT.read_text()})
    reports = [
        run_cli("check", CONTRACT, fixture, "--format", "json", offline=True).stdout
        for fixture in (PASS, FAIL)
    ]
    baseline, current = [
        store.dispatch(
            "/api/import-report", {"project": project["id"], "document": report}
        )["id"]
        for report in reports
    ]
    store.dispatch("/api/settings", {"project": project["id"], "baseline": baseline})
    return project, baseline, current


def _call(store, project, action, **data):
    return store.dispatch(f"/api/{action}", {"project": project["id"], **data})


def test_large_history_keeps_old_baseline_and_stable_pages_during_inserts(tmp_path):
    root = tmp_path / "source"
    with closing(Workspace(root)) as source:
        project, baseline, newest = _archive_with_evidence(source)
        other = {
            **project,
            "id": uuid4().hex,
            "title": "Another project",
            "baseline": "",
        }
        source._save(other, CONTRACT.read_bytes())
        for index in range(104):
            source._save(
                {**other, "title": f"Case {index:03}", "id": uuid4().hex},
                CONTRACT.read_bytes(),
            )
        first = source.dispatch("/api/project-list", {})
        assert len(first["items"]) == 20
        source._save(
            {**other, "title": "Inserted after page one", "id": uuid4().hex},
            CONTRACT.read_bytes(),
        )
        identifiers = [row["id"] for row in first["items"]]
        page = first
        while page["next"]:
            page = source.dispatch("/api/project-list", page["next"])
            identifiers.extend(row["id"] for row in page["items"])
        assert len(identifiers) == len(set(identifiers)) == 106
        assert project["id"] in identifiers
        search = source.dispatch(
            "/api/project-list", {"title": "Case 003", "operation": "/items/"}
        )
        assert [row["title"] for row in search["items"]] == ["Case 003"]
        with pytest.raises(InputError, match="history page"):
            source.dispatch("/api/project-list", {"before": -1})

        evidence = _call(source, project, "export", run=newest, format="evidence")[
            "text"
        ]
        historical = [uuid4().hex for _ in range(250)]
        with source.db:
            source.db.executemany(
                "INSERT INTO runs VALUES (?,?,'2026-03-10T09:30:00+00:00','complete',?,?,NULL)",
                [
                    (
                        identifier,
                        project["id"],
                        '{"kind":"import","scope":"synthetic","operations":["GET /items/{id}"]}',
                        evidence.encode(),
                    )
                    for identifier in historical
                ],
            )
            source.db.execute(
                "INSERT INTO runs VALUES (?,?,'2026-03-10T09:30:00+00:00','complete','{}',NULL,NULL)",
                (uuid4().hex, other["id"]),
            )
        first = _call(source, project, "run-list")
        assert [row["id"] for row in first["items"]] == list(reversed(historical[-20:]))
        late = _call(source, project, "import-report", document=evidence)["id"]
        ids = [row["id"] for row in first["items"]]
        page = first
        while page["next"]:
            page = _call(source, project, "run-list", **page["next"])
            ids.extend(row["id"] for row in page["items"])
        assert len(ids) == len(set(ids)) == 252
        assert ids[-1] == baseline and late not in ids
        search = _call(
            source, project, "run-list", day="2026-03-10", operation="GET /items/{id}"
        )
        assert [row["id"] for row in search["items"]] == list(
            reversed(historical[-20:])
        )
        assert not _call(source, other, "run-list", operation="/items/")["items"]
        with pytest.raises(InputError, match="YYYY-MM-DD"):
            _call(source, project, "run-list", day="2026-02-31")
        assert len(_call(source, project, "history")) == 100
    with closing(Workspace(root)) as reopened:
        payload = _call(reopened, project, "project", run=late, include_baseline=True)
        assert any(row["id"] == baseline for row in payload["runs"])
        oldest = _call(reopened, project, "project", run=baseline)["runs"]
        assert oldest[-1]["id"] == baseline
        delta = _call(reopened, project, "review", run=late)["model"]["comparison"][
            "diff"
        ]
        assert delta["counts"]["new_failure"] == 1


def test_wal_backup_restores_findings_and_never_resumes_work(tmp_path, monkeypatch):
    root = tmp_path / "data"
    before = tmp_path / "snapshot"
    restored = tmp_path / "restored"
    with closing(Workspace(root)) as source:
        project, _, current = _archive_with_evidence(source)
        delta = _call(source, project, "review", run=current)["model"]["comparison"][
            "diff"
        ]
        fingerprint = delta["changes"][0]["current"]["fingerprint"]
        _call(
            source,
            project,
            "exception",
            fingerprint=fingerprint,
            expires_on="9999-12-31",
            reason="Synthetic exception",
        )
        pending, uncommitted = uuid4().hex, uuid4().hex
        statement = "INSERT INTO runs VALUES (?,?,'2026-03-10T09:30:00+00:00','running','{}',NULL,NULL)"
        with source.db:
            source.db.execute(statement, (pending, project["id"]))
        source.credentials[(project["id"], "", "admin")] = "synthetic-token"
        (source.work / "private-progress").write_text("worker data")
        with closing(sqlite3.connect(root / archive.DATABASE)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute(statement, (uncommitted, project["id"]))
            source.dispatch("/api/backup", {"destination": str(before)})
            writer.commit()
        assert {file.name for file in before.iterdir()} == {archive.DATABASE}
        assert not (before.stat().st_mode & 0o077)
        snapshot = (before / archive.DATABASE).read_bytes()
        assert b"synthetic-token" not in snapshot
        source.dispatch(
            "/api/restore", {"source": str(before), "destination": str(restored)}
        )
        with pytest.raises(InputError, match="new archive directory"):
            source.dispatch("/api/backup", {"destination": str(before)})
        assert (before / archive.DATABASE).read_bytes() == snapshot
        with pytest.raises(InputError, match="outside"):
            source.dispatch("/api/backup", {"destination": str(root / "backup")})
        with closing(Workspace(restored)) as copy:
            history = {row["id"]: row for row in _call(copy, project, "history")}
            assert uncommitted not in history
            assert history[pending]["state"] == "interrupted"
            assert not copy.active and not copy.credentials
            verified = _call(copy, project, "review", run=current)["model"][
                "comparison"
            ]["diff"]
            assert (
                verified
                == _call(source, project, "review", run=current)["model"]["comparison"][
                    "diff"
                ]
            )
            assert verified["changes"][0]["exception"]["expires_on"] == "9999-12-31"

        # A failed publication and a bad source leave the last valid snapshot intact.
        for name, source_version in [("bad", None), ("future", 99)]:
            broken = tmp_path / name
            broken.mkdir()
            file = broken / archive.DATABASE
            if source_version is None:
                file.write_bytes(b"bad database")
            else:
                file.write_bytes(snapshot)
                with closing(sqlite3.connect(file)) as db:
                    db.execute(f"PRAGMA user_version={source_version}")
            destination = tmp_path / f"restored-{name}"
            with pytest.raises(InputError):
                source.dispatch(
                    "/api/restore",
                    {"source": str(broken), "destination": str(destination)},
                )
            assert not destination.exists()
        with monkeypatch.context() as patch:

            def interrupt(*_):
                raise KeyboardInterrupt

            patch.setattr(Path, "replace", interrupt)
            with pytest.raises(KeyboardInterrupt):
                source.dispatch(
                    "/api/backup", {"destination": str(tmp_path / "interrupted")}
                )
        assert not (tmp_path / "interrupted").exists()
        assert (before / archive.DATABASE).read_bytes() == snapshot
        assert (
            _call(source, project, "review", run=current)["raw"]["counts"]["FAIL"] == 1
        )

    legacy = tmp_path / "legacy"
    shutil.copytree(before, legacy)
    with closing(sqlite3.connect(legacy / archive.DATABASE)) as db, db:
        db.execute("DROP TABLE recent_findings")
        db.execute("PRAGMA user_version=1")
    with closing(Workspace(root)) as source:
        migrated = tmp_path / "migrated"
        source.dispatch(
            "/api/restore", {"source": str(legacy), "destination": str(migrated)}
        )
        with closing(Workspace(migrated)) as copy:
            assert copy.db.execute("PRAGMA user_version").fetchone()[0] == 3
            assert (
                _call(copy, project, "review", run=current)["model"]["comparison"][
                    "diff"
                ]
                == verified
            )
        with closing(sqlite3.connect(legacy / archive.DATABASE)) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 1

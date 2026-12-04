"""Maintain the project history shown on the home screen when evidence is saved."""

import json
import sqlite3

from endnext.baseline import CheckKey
from endnext.evidence import SCHEMA_RULE
from endnext.inputs import InputError, Json, JsonObject, decode_json

from .actions import saved_report


def migrate(db: sqlite3.Connection, schema: int) -> None:
    with db:
        db.execute("BEGIN IMMEDIATE")
        if schema == 2:
            db.execute("DROP TABLE recent_findings")
        db.execute("""
            CREATE TABLE recent_findings (
                project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                context TEXT NOT NULL, check_id TEXT NOT NULL, field TEXT NOT NULL,
                constraint_id TEXT NOT NULL,
                operation TEXT NOT NULL, verdict TEXT NOT NULL,
                changed_run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                verified_run TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                changed_order INTEGER NOT NULL,
                PRIMARY KEY (project, context, check_id, field, constraint_id)
            )
        """)
        db.execute(
            "CREATE INDEX recent_findings_run ON recent_findings(project, changed_order DESC)"
        )
        for sequence, project, run, state, payload, evidence in db.execute(
            "SELECT rowid, project, id, state, payload, evidence FROM runs "
            "WHERE evidence IS NOT NULL ORDER BY rowid"
        ):
            metadata = decode_json(payload.encode(), "run")
            record(db, sequence, project, run, state, metadata, evidence)
            db.execute(
                "UPDATE runs SET payload=? WHERE id=?", (json.dumps(metadata), run)
            )
        db.execute("PRAGMA user_version = 3")


def record(
    db: sqlite3.Connection,
    sequence: int,
    project: str,
    run: str,
    state: str,
    metadata: JsonObject,
    evidence: bytes | None,
) -> None:
    if evidence is None:
        return
    try:
        report = saved_report(evidence)
    except InputError:
        return
    for label, verdicts in (
        ("A check failed", ("FAIL",)),
        ("Some checks still need evidence", ("INCONCLUSIVE", "SKIPPED", "ERROR")),
        ("A check needs attention", ("WARN",)),
        ("The recorded checks passed", ("PASS",)),
    ):
        if any(report.counts[verdict] for verdict in verdicts):
            metadata["headline"] = label
            break
    if state != "complete" or metadata.get("kind") not in ("scan", "suite", "check"):
        return
    context = json.dumps(
        [metadata.get(part) for part in ("environment", "prefix", "digest")]
    )
    for case in report.cases:
        reported_schema = [
            assertion
            for assertion in case.assertions
            if assertion.constraint is not None
        ]
        if reported_schema and not any(item.truncated for item in reported_schema):
            key = CheckKey.for_case(case, SCHEMA_RULE)
            present = {(item.field or "", item.constraint) for item in reported_schema}
            match = (project, context, key.fingerprint(None))
            absent = db.execute(
                "SELECT field, constraint_id FROM recent_findings WHERE project=? AND context=? "
                "AND check_id=? AND verdict='FAIL' AND constraint_id<>''",
                match,
            ).fetchall()
            db.executemany(
                "UPDATE recent_findings SET verdict='PASS', changed_run=?, verified_run=?, changed_order=? "
                "WHERE project=? AND context=? AND check_id=? AND field=? AND constraint_id=?",
                (
                    (run, run, sequence, *match, field, constraint)
                    for field, constraint in absent
                    if (field, constraint) not in present
                ),
            )
        for assertion in case.assertions:
            key = CheckKey.for_case(case, assertion.rule)
            match = (project, context, key.fingerprint(None))
            if assertion.verdict == "PASS":
                db.execute(
                    "UPDATE recent_findings SET verdict='PASS', changed_run=?, "
                    "verified_run=?, changed_order=? "
                    "WHERE project=? AND context=? AND check_id=? AND verdict<>'PASS'",
                    (run, run, sequence, *match),
                )
            elif assertion.verdict in {"FAIL", "WARN"}:
                db.execute(
                    """INSERT INTO recent_findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project, context, check_id, field, constraint_id) DO UPDATE SET
                        verified_run=excluded.verified_run,
                        changed_run=CASE WHEN verdict=excluded.verdict THEN changed_run ELSE excluded.changed_run END,
                        changed_order=CASE WHEN verdict=excluded.verdict THEN changed_order ELSE excluded.changed_order END,
                        verdict=excluded.verdict""",
                    (
                        *match,
                        assertion.field or "",
                        assertion.constraint or "",
                        f"{key.method} {key.path_template}",
                        assertion.verdict,
                        run,
                        run,
                        sequence,
                    ),
                )


def latest(db: sqlite3.Connection, project: str, latest_run: str) -> JsonObject | None:
    row = db.execute(
        "SELECT finding.changed_run, finding.verified_run, run.started, "
        "finding.operation, finding.field, finding.verdict FROM recent_findings finding "
        "JOIN runs run ON run.id=finding.changed_run WHERE finding.project=? "
        "ORDER BY finding.changed_order DESC, finding.verdict, finding.operation, finding.field LIMIT 1",
        (project,),
    ).fetchone()
    if row is None:
        return None
    changed_run, verified_run, started, operation, field, verdict = row
    return {
        "run": changed_run,
        "started": started,
        "operation": operation,
        "field": field,
        "verdict": verdict,
        "unverified": verdict != "PASS" and verified_run != latest_run,
    }


def previous_unverified(
    db: sqlite3.Connection, project: str, newest_run: str, change_run: str
) -> list[Json]:
    return [
        {
            "run": run,
            "started": started,
            "operation": operation,
            "field": field,
            "verdict": verdict,
        }
        for run, started, operation, field, verdict in db.execute(
            "SELECT finding.changed_run, run.started, finding.operation, finding.field, finding.verdict "
            "FROM recent_findings finding JOIN runs run ON run.id=finding.changed_run "
            "WHERE finding.project=? AND finding.verified_run<>? AND finding.changed_run<>? "
            "AND finding.verdict<>'PASS' ORDER BY finding.changed_order DESC, finding.operation, finding.field LIMIT 5",
            (project, newest_run, change_run),
        )
    ]

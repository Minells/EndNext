"""Read bounded pages of project and run metadata from SQLite."""

import re
import sqlite3
from datetime import date

from endnext.inputs import InputError, JsonObject, decode_json

_PAGE_SIZE = 20


def _filter(data: JsonObject, key: str, limit: int) -> str:
    value = data.get(key, "")
    if (
        not isinstance(value, str)
        or len(value) > limit
        or value
        and not value.isprintable()
    ):
        raise InputError("Enter a valid history filter.")
    return value.strip()


def _day(data: JsonObject) -> str:
    value = _filter(data, "day", 10)
    if value:
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError:
            raise InputError("Choose a date in YYYY-MM-DD format.") from None
    return value


def _cursor(data: JsonObject) -> int:
    value = data.get("before", 2**63 - 1)
    if type(value) is not int or not 1 <= value < 2**63:
        raise InputError("Load a fresh history page before continuing.")
    return value


def project_page(
    db: sqlite3.Connection, data: JsonObject
) -> tuple[list[JsonObject], JsonObject | None]:
    changed = _filter(data, "changed", 25)
    if changed and not re.fullmatch(r"[0-9T:+-]{25}", changed):
        raise InputError("Load a fresh project page before continuing.")
    title = _filter(data, "title", 300)
    operation = _filter(data, "operation", 4096)
    day = _day(data)
    rows = db.execute(
        """
        SELECT p.changed,p.rowid,p.id,
               json_extract(p.payload,'$.title'),json_extract(p.payload,'$.origin'),
               json_extract(p.payload,'$.version'),json_extract(p.payload,'$.baseline')
        FROM projects p
        WHERE (?='' OR (p.changed,p.rowid)<(?,?))
          AND (?='' OR substr(p.changed,1,10)=?)
          AND (?='' OR instr(lower(json_extract(p.payload,'$.title')),lower(?))>0)
          AND (?='' OR EXISTS(
              SELECT 1 FROM json_each(p.payload,'$.operations') o
              WHERE instr(json_extract(o.value,'$.key'),?)>0
          ))
        ORDER BY p.changed DESC,p.rowid DESC LIMIT ?
        """,
        (
            changed,
            changed,
            _cursor(data),
            day,
            day,
            title,
            title,
            operation,
            operation,
            _PAGE_SIZE + 1,
        ),
    ).fetchall()
    page = rows[:_PAGE_SIZE]
    next_page = (
        {"changed": page[-1][0], "before": page[-1][1]}
        if len(rows) > _PAGE_SIZE
        else None
    )
    return [
        {
            "id": identifier,
            "title": title,
            "origin": origin,
            "version": version,
            "baseline": baseline,
        }
        for _, _, identifier, title, origin, version, baseline in page
    ], next_page


def run_page(db: sqlite3.Connection, project: str, data: JsonObject) -> JsonObject:
    operation = _filter(data, "operation", 4096)
    day = _day(data)
    rows = db.execute(
        """
        SELECT r.rowid,r.id,r.started,r.state,r.payload,r.evidence IS NOT NULL,r.observation IS NOT NULL
        FROM runs r
        WHERE r.project=? AND r.rowid<?
          AND (?='' OR substr(r.started,1,10)=?)
          AND (?='' OR EXISTS(
              SELECT 1 FROM json_each(r.payload,'$.operations') o
              WHERE instr(o.value,?)>0
          ))
        ORDER BY r.rowid DESC LIMIT ?
        """,
        (project, _cursor(data), day, day, operation, operation, _PAGE_SIZE + 1),
    ).fetchall()
    page = rows[:_PAGE_SIZE]
    return {
        "items": [
            {
                **decode_json(payload.encode(), "run"),
                "id": run,
                "started": started,
                "state": state,
                "has_evidence": bool(evidence),
                "has_observation": bool(observation),
            }
            for _, run, started, state, payload, evidence, observation in page
        ],
        "next": {"before": page[-1][0]} if len(rows) > _PAGE_SIZE else None,
    }

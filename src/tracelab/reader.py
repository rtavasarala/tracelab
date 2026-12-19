"""Read an ordered event table. Persist only structural fields and predicted labels."""

import os
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

from .policy import parse


@dataclass(frozen=True)
class Columns:
    table: str = "events"
    session: str = "session_id"
    position: str = "position"
    role: str = "role"
    text: str = "content"
    call: str | None = None
    tool: str | None = None
    deleted: str | None = None


@contextmanager
def new_database(destination: Path):
    """Publish an owner-only database after success. Never replace a file."""
    if os.path.lexists(destination):
        raise FileExistsError
    with TemporaryDirectory(dir=destination.parent) as folder:
        staging = Path(folder) / "stage.sqlite"
        with closing(sqlite3.connect(staging)) as db, db:
            yield db
        staging.chmod(0o600)
        os.link(staging, destination)


def demo_database(path: Path):
    with new_database(path) as db:
        db.executescript("""
        CREATE TABLE events(session_id TEXT,position INTEGER,role TEXT,content TEXT,
            call_id TEXT,tool_name TEXT,deleted_at TEXT,PRIMARY KEY(session_id,position));
        INSERT INTO events VALUES
            ('a',10,'user','Find the nearest star.',NULL,NULL,NULL),
            ('a',20,'tool_request',NULL,'1','lookup',NULL),
            ('a',30,'tool_result','A fictional result','1','lookup',NULL),
            ('a',40,'assistant','The lookup returned a result.',NULL,NULL,NULL),
            ('b',10,'user','Compare these two star charts.',NULL,NULL,NULL),
            ('b',20,'tool_request',NULL,'1','lookup',NULL),
            ('b',30,'user','Write a short caption.',NULL,NULL,NULL);
        """)


def query(db, cols: Columns):
    # Validate against the schema before quoting. Never execute caller-supplied SQL.
    if not db.execute(
        "SELECT 1 FROM sqlite_schema WHERE type IN ('table','view') AND name=?", (cols.table,)
    ).fetchone():
        raise ValueError("Missing event table or view")
    fields = {r[1] for r in db.execute("SELECT * FROM pragma_table_info(?)", (cols.table,))}

    def quote(name):
        return '"' + name.replace('"', '""') + '"'

    def column(name):
        if name is None:
            return "NULL"
        if name not in fields:
            raise ValueError("Missing mapped column")
        return quote(name)

    if (cols.call is None) != (cols.tool is None):
        raise ValueError("Map both call and tool columns together")
    session, position, role, body, call, tool, deleted = map(
        column,
        (cols.session, cols.position, cols.role, cols.text, cols.call, cols.tool, cols.deleted),
    )
    return db.execute(f"""SELECT {session}, {position}, {role},
        CASE WHEN {role}='user' THEN {body} END, {call}, {tool}
        FROM {quote(cols.table)} WHERE {deleted} IS NULL
        ORDER BY {session} COLLATE BINARY, {position}""")


def classify_session(rows):
    events = []
    calls = defaultdict(list)
    previous = None
    for _, position, role, content, call, tool in rows:
        if not isinstance(position, int) or (previous is not None and position <= previous):
            raise ValueError("Positions must be unique integers within each session")
        previous = position
        if role not in {"user", "assistant", "system", "tool_request", "tool_result"}:
            raise ValueError("Unsupported role. Normalize roles in a local view.")
        decision = {}
        if role == "user":
            if content is not None and not isinstance(content, str):
                raise ValueError("User content must be text or NULL")
            decision = parse(content or "")
        event = dict(
            role=role,
            intent=decision.get("intent"),
            handling=decision.get("handling"),
            link=None,
            peer=None,
        )
        events.append(event)
        if role in {"tool_request", "tool_result"}:
            if call is None or (isinstance(call, (str, bytes)) and not call.strip()):
                event["link"] = "missing_id"
            else:
                calls[call].append((len(events), tool, event))

    for group in calls.values():
        if len(group) == 1:
            row = group[0][2]
            row["link"] = "request_only" if row["role"] == "tool_request" else "result_only"
            continue
        if [r["role"] for _, _, r in group] != ["tool_request", "tool_result"]:
            for _, _, row in group:
                row["link"] = "ambiguous"
            continue
        (i, a, req), (j, b, res) = group
        if not isinstance(a, str) or not a.strip() or a != b:
            req["link"] = res["link"] = "mismatched"
            continue
        req.update(link="paired", peer=j)
        res.update(link="paired", peer=i)
    return events


@contextmanager
def snapshot(path: Path):
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN")
        yield db


def scan_database(path: Path, cols: Columns = Columns(), catalog: Path | None = None) -> dict:
    from contextlib import nullcontext

    roles, intents, handling, requests, results = (Counter() for _ in range(5))
    sessions = 0
    with snapshot(path) as db, new_database(catalog) if catalog else nullcontext() as out:
        if out:
            out.execute("""CREATE TABLE events(
                session_num INTEGER, step INTEGER, role TEXT, intent TEXT, handling TEXT,
                link TEXT, peer INTEGER, PRIMARY KEY(session_num,step))""")
        for key, rows in groupby(query(db, cols), lambda row: row[0]):
            if key is None or (isinstance(key, (str, bytes)) and not key.strip()):
                raise ValueError("A session identifier is missing")
            sessions += 1
            events = classify_session(rows)
            for event in events:
                role = event["role"]
                roles[role] += 1
                if role == "user":
                    intents[event["intent"]] += 1
                    handling[event["handling"]] += 1
                if role == "tool_request":
                    requests[event["link"]] += 1
                if role == "tool_result":
                    results[event["link"]] += 1
            if out:
                out.executemany(
                    "INSERT INTO events VALUES (?,?,?,?,?,?,?)",
                    (
                        (sessions, n, e["role"], e["intent"], e["handling"], e["link"], e["peer"])
                        for n, e in enumerate(events, 1)
                    ),
                )
        if requests["paired"] != results["paired"]:
            raise ValueError("Unbalanced tool links")
    return dict(
        sessions=sessions,
        events=sum(roles.values()),
        roles=dict(roles),
        intents=dict(intents),
        handling=dict(handling),
        requests=dict(requests),
        results=dict(results),
    )

import json
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from tracelab.bench import score
from tracelab.policy import parse
from tracelab.reader import Columns, demo_database, scan_database, snapshot

LINKS = Columns(call="call_id", tool="tool_name", deleted="deleted_at")


def test_demo_is_read_only_and_preserves_order(tmp_path):
    path = tmp_path / "source #1.sqlite"
    catalog = tmp_path / "output.db"
    demo_database(path)
    before = path.read_bytes()
    result = scan_database(path, LINKS, catalog)
    assert result["sessions"] == 2 and result["events"] == 7
    assert result["requests"] == {"paired": 1, "request_only": 1}
    assert result["intents"] == {"retrieve": 1, "compare": 1, "draft": 1}
    assert path.read_bytes() == before
    with snapshot(path) as db, pytest.raises(sqlite3.OperationalError):
        db.execute("DELETE FROM events")
    with snapshot(catalog) as db:
        assert db.execute(
            "SELECT session_num,step,peer FROM events WHERE link='paired' ORDER BY step"
        ).fetchall() == [(1, 2, 3), (1, 3, 2)]
    assert catalog.stat().st_mode & 0o077 == 0
    for out in [path, catalog]:
        with pytest.raises(FileExistsError):
            scan_database(path, LINKS, out)
    assert path.read_bytes() == before


def test_identifiers_and_content_never_reach_output(tmp_path):
    path = tmp_path / "source.sqlite"
    out = tmp_path / "index.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        CREATE TABLE "custom table"(thread TEXT, seq INTEGER, who TEXT, "body text" TEXT, c TEXT,t TEXT,removed TEXT);
        INSERT INTO "custom table" VALUES
        ('CANARY_session',30,'tool_request','CANARY_args','CANARY_call','CANARY_tool',NULL),
        ('CANARY_session',5,'user','Find CANARY_data',NULL,NULL,NULL),
        ('CANARY_session',80,'assistant','CANARY_response',NULL,NULL,NULL),
        ('CANARY_session',99,'user','Send CANARY_deleted',NULL,NULL,'gone');
        """)
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "tracelab",
            "scan",
            str(path),
            "--table",
            "custom table",
            "--session",
            "thread",
            "--position",
            "seq",
            "--role",
            "who",
            "--text",
            "body text",
            "--call",
            "c",
            "--tool",
            "t",
            "--deleted",
            "removed",
            "--catalog",
            str(out),
        ],
        capture_output=True,
        check=True,
    )
    assert b"CANARY" not in (run.stdout + run.stderr + out.read_bytes())
    assert json.loads(run.stdout)["intents"] == {"retrieve": 1}
    assert json.loads(run.stdout)["events"] == 3


@pytest.mark.parametrize(
    "changes",
    [
        "UPDATE events SET role='unexpected' WHERE position=30",
        "UPDATE events SET session_id=NULL WHERE position=30",
        "UPDATE events SET content=x'0102' WHERE role='user'",
        "UPDATE events SET position='string' WHERE position=10",
    ],
)
def test_malformed_input_cannot_publish_partial_catalog(tmp_path, changes):
    path = tmp_path / "demo.db"
    demo_database(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(changes)
    out = tmp_path / "new.db"
    with pytest.raises(ValueError):
        scan_database(path, LINKS, out)
    assert not out.exists()


def test_invalid_schema_and_duplicate_positions(tmp_path):
    path = tmp_path / "demo.db"
    with pytest.raises(FileNotFoundError):
        scan_database(path)
    assert not path.exists()
    demo_database(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE VIEW repeated AS SELECT * FROM events UNION ALL SELECT * FROM events")
    for cols in [
        Columns(text="missing"),
        Columns(call="call_id"),
        Columns(table='events"; DROP TABLE events; --'),
        Columns(table="repeated"),
    ]:
        with pytest.raises(ValueError):
            scan_database(path, cols)
    assert scan_database(path)["events"] == 7


def test_tool_pairing_does_not_infer_outcomes(tmp_path):
    path = tmp_path / "demo.db"
    demo_database(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
        UPDATE events SET tool_name='other' WHERE role='tool_result';
        INSERT INTO events VALUES
          ('b',40,'tool_request',NULL,'1','lookup',NULL),
          ('b',50,'tool_result',NULL,'1','lookup',NULL),
          ('b',60,'tool_result',NULL,'2','lookup',NULL),
          ('b',70,'tool_request',NULL,NULL,'lookup',NULL);
        """)
    report = scan_database(path, LINKS)
    assert report["requests"] == {"ambiguous": 2, "mismatched": 1, "missing_id": 1}
    assert report["results"] == {"ambiguous": 1, "mismatched": 1, "result_only": 1}


def test_projection_checks_event_conservation(tmp_path):
    pytest.importorskip("harbor")
    from tracelab.atif import validate

    path = tmp_path / "demo.db"
    catalog = tmp_path / "index.db"
    demo_database(path)
    scan_database(path, LINKS, catalog)
    assert validate(catalog) == dict(sessions=2, events=7, steps=6, observations=1)
    with closing(sqlite3.connect(catalog)) as db, db:
        db.execute("UPDATE events SET peer=1 WHERE step=3")
    with pytest.raises(ValueError, match="link"):
        validate(catalog)


def test_baseline_is_advisory_and_predicts_multiple_intents():
    assert parse("Find the book and send it") == dict(intent="mixed", handling="review_action")
    assert parse("") == dict(intent="unclear", handling="clarify")
    assert parse("Write a poem") == dict(intent="draft", handling="prepare")
    report = score()
    assert report["scores"]["all"]["total"] == 36
    assert len(report["errors"]) + report["scores"]["all"]["correct"] == 36

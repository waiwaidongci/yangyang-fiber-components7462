"""Integration tests for corrections, holds, draws, and the race ordering.

These run against a real PostgreSQL when ``DATABASE_URL`` points at an empty
database. They are skipped otherwise so the fast domain tests stay runnable
without infrastructure.
"""
import os
import threading

import pytest

psycopg = pytest.importorskip("psycopg")

DATABASE_URL = os.getenv("DATABASE_URL")

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="DATABASE_URL is not set")


@pytest.fixture(scope="module")
def db():
    from src import database

    database.pool.open(wait=True)
    database.migrate()
    with database.pool.connection() as conn:
        conn.execute(
            "TRUNCATE basis_draws, bale_corrections, ledger_entries, reviews, runs, "
            "datasets, audit_events, users RESTART IDENTITY CASCADE"
        )
    yield database
    database.pool.close()


def _seed_user(conn, role="reviewer"):
    from uuid import uuid4

    uid = uuid4()
    conn.execute(
        "INSERT INTO users(id,username,role,password_hash) VALUES (%s,%s,%s,%s)"
        " ON CONFLICT(username) DO NOTHING",
        (uid, f"u-{role}-{uid.hex[:8]}", role, "x"),
    )
    return conn.execute("SELECT id FROM users WHERE username=%s", (f"u-{role}-{uid.hex[:8]}",)).fetchone()["id"]


def _approved_run(conn, dataset_id, actor_id, eligible=True):
    """Insert a succeeded, approved run carrying a blind handoff."""
    from uuid import uuid4

    rid = uuid4()
    handoff = {
        "metric": "worst_blind_error", "operator": "<=", "threshold": 0.08,
        "observed": 0.04 if eligible else 0.2,
        "fitted_error": 0.02,
        "computation": "computed",
        "eligible": eligible,
        "release_blocked": False,
        "action": "publish_fiber_basis" if eligible else "rescan_mixed_bales",
        "rounds": [], "review_ids": [],
    }
    report = {
        "dataset_sha256": "0" * 64, "observations": 10,
        "metrics": {"relative_error": 0.02},
        "diagnostics": {}, "validation": {"status": "computed", "worst_error": handoff["observed"], "rounds": []},
        "handoff": handoff,
        "artifact": {"columns": ["id", "instrument", "bale"], "records": []},
    }
    from psycopg.types.json import Jsonb

    conn.execute(
        """INSERT INTO runs(id,dataset_id,created_by,state,parameters,report,finished_at)
        VALUES (%s,%s,%s,'succeeded',%s,%s,now())""",
        (rid, dataset_id, actor_id, Jsonb({"components": 2}), Jsonb(report)),
    )
    conn.execute(
        "INSERT INTO reviews(run_id,reviewer_id,verdict,note) VALUES (%s,%s,'approve','approved')",
        (rid, actor_id),
    )
    return rid


def _dataset(conn, name):
    from uuid import uuid4
    from psycopg.types.json import Jsonb

    did = uuid4()
    conn.execute(
        "INSERT INTO datasets(id,name,checksum,rows,row_count) VALUES (%s,%s,%s,%s,1)",
        (did, name, "0" * 64, Jsonb([{"id": "x"}])),
    )
    return did


def test_correction_puts_basis_on_hold_and_refuses_new_draw(db):
    from src.errors import Problem
    from src.services import handoff

    with db.pool.connection() as conn:
        reviewer = _seed_user(conn, "reviewer")
        dataset_id = _dataset(conn, "hold-case")
        run_id = _approved_run(conn, dataset_id, reviewer)

    # First shift draws before any correction.
    first = handoff.draw(str(run_id), "shift-1", str(reviewer))
    assert first["ledger_seq"] >= 1

    # Late correction confirms 串样.
    result = handoff.record_correction(str(dataset_id), "bale-001", True, "confirmed cross-contamination", str(reviewer))
    assert result["hold"]["on_hold"] is True
    assert result["hold"]["contaminated_bales"]

    # New shift cannot draw.
    with pytest.raises(Problem) as caught:
        handoff.draw(str(run_id), "shift-2", str(reviewer))
    assert caught.value.code == "basis_on_hold"

    # Existing shift can still re-read its frozen handoff and blind evidence.
    view = handoff.handoff_view(first["id"])
    assert view["release"]["run_id"] == str(run_id)
    assert view["validation"]["status"] == "computed"
    assert view["hold_after_draw"]["on_hold"] is True


def test_draw_posted_before_correction_is_kept(db):
    from src.services import handoff

    with db.pool.connection() as conn:
        reviewer = _seed_user(conn, "reviewer")
        dataset_id = _dataset(conn, "order-draw-first")
        run_id = _approved_run(conn, dataset_id, reviewer)

    drawn = handoff.draw(str(run_id), "shift-a", str(reviewer))
    handoff.record_correction(str(dataset_id), "bale-009", True, "late confirmed 串样", str(reviewer))
    view = handoff.handoff_view(drawn["id"])
    assert view["release"]["artifact"] == {"columns": ["id", "instrument", "bale"], "records": []}


def test_correction_posted_before_draw_blocks_it(db):
    from src.errors import Problem
    from src.services import handoff

    with db.pool.connection() as conn:
        reviewer = _seed_user(conn, "reviewer")
        dataset_id = _dataset(conn, "order-correction-first")
        run_id = _approved_run(conn, dataset_id, reviewer)

    handoff.record_correction(str(dataset_id), "bale-010", True, "confirmed 串样 before shift", str(reviewer))
    with pytest.raises(Problem) as caught:
        handoff.draw(str(run_id), "shift-b", str(reviewer))
    assert caught.value.code == "basis_on_hold"


def test_concurrent_correction_and_draw_are_ordered_by_ledger(db):
    """Whatever the interleaving, exactly the draw or the correction wins."""
    from src.errors import Problem
    from src.services import handoff

    outcomes = {}
    for attempt in range(5):
        with db.pool.connection() as conn:
            reviewer = _seed_user(conn, "reviewer")
            dataset_id = _dataset(conn, f"race-{attempt}")
            run_id = _approved_run(conn, dataset_id, reviewer)

        barrier = threading.Barrier(2)
        result = {}

        def do_draw():
            barrier.wait()
            try:
                result["draw"] = handoff.draw(str(run_id), f"shift-{attempt}", str(reviewer))
            except Problem as error:
                result["draw_error"] = error.code

        def do_correct():
            barrier.wait()
            result["correction"] = handoff.record_correction(
                str(dataset_id), "bale-1", True, "confirmed 串样 during draw", str(reviewer)
            )

        threads = [threading.Thread(target=do_draw), threading.Thread(target=do_correct)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        with db.pool.connection() as conn:
            rows = conn.execute(
                "SELECT kind, seq FROM ledger_entries WHERE dataset_id=%s ORDER BY seq",
                (dataset_id,),
            ).fetchall()
        kinds = [row["kind"] for row in rows]
        # If the draw committed first it precedes the correction; if the
        # correction committed first the draw is refused and never appears.
        if "draw" in result:
            assert kinds == ["draw", "correction"], kinds
            view = handoff.handoff_view(result["draw"]["id"])
            assert view["hold_after_draw"]["on_hold"] is True
        else:
            assert result.get("draw_error") == "basis_on_hold"
            assert kinds == ["correction"], kinds
        outcomes[attempt] = "draw" if "draw" in result else "blocked"

    # Ensure the race was actually exercised at least once in each direction
    # is not guaranteed, but at least every attempt resolved consistently.
    assert set(outcomes.values()) <= {"draw", "blocked"}


def test_unconfirming_latest_correction_clears_hold(db):
    from src.services import handoff

    with db.pool.connection() as conn:
        reviewer = _seed_user(conn, "reviewer")
        dataset_id = _dataset(conn, "unconfirm")
        run_id = _approved_run(conn, dataset_id, reviewer)

    first = handoff.record_correction(str(dataset_id), "bale-7", True, "confirmed 串样", str(reviewer))
    assert first["hold"]["on_hold"] is True
    second = handoff.record_correction(str(dataset_id), "bale-7", False, "re-inspection cleared the bale", str(reviewer))
    assert second["changed"] is True
    assert second["hold"]["on_hold"] is False
    # A new shift can draw again once the hold clears.
    drawn = handoff.draw(str(run_id), "shift-after-clear", str(reviewer))
    assert drawn["ledger_seq"] > second["correction"]["ledger_seq"]


def test_hold_is_scoped_to_the_contaminated_dataset(db):
    from src.errors import Problem
    from src.services import handoff

    with db.pool.connection() as conn:
        reviewer = _seed_user(conn, "reviewer")
        dirty = _dataset(conn, "dirty-batch")
        clean = _dataset(conn, "clean-batch")
        dirty_run = _approved_run(conn, dirty, reviewer)
        clean_run = _approved_run(conn, clean, reviewer)

    handoff.record_correction(str(dirty), "bale-3", True, "confirmed 串样 on dirty batch", str(reviewer))
    with pytest.raises(Problem) as caught:
        handoff.draw(str(dirty_run), "shift-dirty", str(reviewer))
    assert caught.value.code == "basis_on_hold"
    # A freshly approved basis on a clean batch is still drawable: the hold did
    # not freeze the whole line, only the batch whose bales were contaminated.
    drawn = handoff.draw(str(clean_run), "shift-clean", str(reviewer))
    assert drawn["release"]["run_id"] == str(clean_run)


def test_ineligible_run_cannot_draw(db):
    from src.errors import Problem
    from src.services import handoff

    with db.pool.connection() as conn:
        reviewer = _seed_user(conn, "reviewer")
        dataset_id = _dataset(conn, "ineligible")
        run_id = _approved_run(conn, dataset_id, reviewer, eligible=False)

    with pytest.raises(Problem) as caught:
        handoff.draw(str(run_id), "shift-x", str(reviewer))
    assert caught.value.code == "release_blocked"

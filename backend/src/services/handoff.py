"""Bale corrections, basis holds, and shift draws.

Release of a basis happens through :func:`draw`, which freezes a snapshot the
shift can hand off from later. A confirmed 串样 (mis-bagged) correction posts to
the same ledger and puts the basis on hold for *new* shifts. Ordering is decided
by ``ledger_entries.seq``: while both a correction and a draw are being posted,
whichever row hits the shared identity sequence first wins. A shift that has
already drawn keeps its snapshot and can still hand off; a shift that arrives
after the correction is refused a new draw.
"""
import copy
from datetime import date, datetime
from uuid import UUID, uuid4

from src.database import pool
from src.domain.contract import bale_key
from src.enums import RunState, Verdict
from src.errors import Problem
from src.models import audit, datasets, ledger, reviews, runs


def _jsonable(value):
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _release_ready(run):
    report = run.get("report") or {}
    handoff = report.get("handoff") or {}
    return (
        run["state"] == RunState.SUCCEEDED
        and handoff.get("computation") == "computed"
        and not handoff.get("release_blocked")
        and handoff.get("eligible") is True
    )


def _lock_dataset(conn, dataset_id):
    """Serialise corrections and draws that touch the same batch.

    Both operations take this row lock before reading the hold and appending to
    the ledger, so the ledger sequence and the committed hold state agree: the
    operation that posts first also commits first.
    """
    return conn.execute("SELECT id FROM datasets WHERE id=%s FOR UPDATE", (dataset_id,)).fetchone()


def _confirmed_contamination(conn, dataset_id):
    # Only the latest correction per bale counts, so a later correction that
    # clears a bale removes it from the hold.
    rows = conn.execute(
        """SELECT DISTINCT ON (bale) bale, confirmed
        FROM bale_corrections WHERE dataset_id=%s
        ORDER BY bale, ledger_seq DESC""",
        (dataset_id,),
    ).fetchall()
    return {bale_key(row["bale"]) for row in rows if row["confirmed"]}


def record_correction(dataset_id, bale, confirmed, evidence, actor_id):
    with pool.connection() as conn:
        if datasets.retrieve(conn, dataset_id) is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        _lock_dataset(conn, dataset_id)
        current = ledger.latest_correction(conn, dataset_id, bale, lock=True)
        if current is not None and current["confirmed"] == confirmed:
            return {"correction": current, "changed": False, "hold": _hold_state(conn, dataset_id)}
        seq = ledger.append(
            conn, "correction", dataset_id, None, actor_id,
            {"bale": bale, "confirmed": confirmed, "evidence": evidence},
        )
        correction = ledger.insert_correction(
            conn, uuid4(), dataset_id, bale, confirmed, evidence, seq, actor_id,
        )
        audit.record(conn, actor_id, "bale.correction", dataset_id, {"bale": bale, "confirmed": confirmed})
        return {"correction": correction, "changed": True, "hold": _hold_state(conn, dataset_id)}


def _hold_state(conn, dataset_id):
    contaminated = sorted(_confirmed_contamination(conn, dataset_id))
    return {"on_hold": bool(contaminated), "contaminated_bales": contaminated}


def hold(dataset_id):
    with pool.connection() as conn:
        if datasets.retrieve(conn, dataset_id) is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        return _hold_state(conn, dataset_id)


def draw(run_id, shift, actor_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id, lock=True)
        if run is None:
            raise Problem(404, "run_missing", "Run was not found.")
        _lock_dataset(conn, run["dataset_id"])
        release = _approved_release(conn, run)
        # Posting the draw and checking the hold happen in one transaction. The
        # ledger seq is allocated here; a correction committed earlier already
        # owns a lower seq and is visible, so a new shift is refused.
        contaminated = sorted(_confirmed_contamination(conn, run["dataset_id"]))
        if contaminated:
            raise Problem(
                409, "basis_on_hold",
                "A late correction confirmed 串样 on this batch. New shifts cannot draw this basis "
                "until a basis without the contaminated bales is approved.",
            )
        seq = ledger.append(
            conn, "draw", run["dataset_id"], run_id, actor_id, {"shift": shift},
        )
        snapshot = {
            "run_id": str(run_id),
            "dataset_id": str(run["dataset_id"]),
            "dataset_sha256": run["report"]["dataset_sha256"],
            "parameters": run["parameters"],
            "handoff": copy.deepcopy(release["handoff"]),
            "validation": copy.deepcopy(release["validation"]),
            "artifact": copy.deepcopy(release["artifact"]),
            "review": copy.deepcopy(release["review"]),
        }
        record = ledger.insert_draw(
            conn, uuid4(), run_id, run["dataset_id"], shift, seq, _jsonable(snapshot), actor_id,
        )
        audit.record(conn, actor_id, "basis.drawn", run_id, {"shift": shift, "ledger_seq": seq})
        return {**record, "release": snapshot}


def _approved_release(conn, run):
    review = reviews.retrieve(conn, run["id"])
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "release_not_approved", "Publication requires reviewer approval.")
    if not _release_ready(run):
        raise Problem(409, "release_blocked", "This run does not have an approved instrument-blind validation.")
    return {
        "handoff": run["report"]["handoff"],
        "validation": run["report"]["validation"],
        "artifact": run["report"]["artifact"],
        "review": review,
    }


def handoff_view(draw_id: UUID):
    """Re-read a shift's frozen basis and the blind evidence it was drawn on.

    Corrections posted after the draw do not change this snapshot, so a shift
    that already drew can hand off even while the dataset is on hold.
    """
    with pool.connection() as conn:
        record = ledger.draw_by_id(conn, draw_id)
        if record is None:
            raise Problem(404, "draw_missing", "That basis draw was not found.")
        held = _hold_state(conn, record["dataset_id"])
    return {
        "draw_id": record["id"],
        "shift": record["shift"],
        "ledger_seq": record["ledger_seq"],
        "drawn_at": record["created_at"],
        "release": record["snapshot"],
        "validation": record["snapshot"]["validation"],
        "hold_after_draw": held,
    }

from psycopg.types.json import Jsonb


CORRECTION = """SELECT c.id, c.dataset_id, c.bale, c.confirmed, c.evidence, c.ledger_seq,
    c.created_at, u.username AS posted_by
    FROM bale_corrections c JOIN users u ON u.id=c.posted_by"""


def append(conn, kind, dataset_id, run_id, actor_id, details):
    """Post one immutable ledger entry and return its monotonic sequence."""
    return conn.execute(
        """INSERT INTO ledger_entries(kind, dataset_id, run_id, actor_id, details)
        VALUES (%s,%s,%s,%s,%s) RETURNING seq""",
        (kind, dataset_id, run_id, actor_id, Jsonb(details)),
    ).fetchone()["seq"]


def corrections(conn, dataset_id):
    return conn.execute(
        f"{CORRECTION} WHERE c.dataset_id=%s ORDER BY c.ledger_seq",
        (dataset_id,),
    ).fetchall()


def latest_correction(conn, dataset_id, bale, lock=False):
    statement = (
        f"SELECT c.id FROM bale_corrections c WHERE c.dataset_id=%s AND c.bale=%s "
        "ORDER BY c.ledger_seq DESC LIMIT 1"
    )
    if lock:
        statement += " FOR UPDATE"
    found = conn.execute(statement, (dataset_id, bale)).fetchone()
    if found is None:
        return None
    return conn.execute(f"{CORRECTION} WHERE c.id=%s", (found["id"],)).fetchone()


def insert_correction(conn, correction_id, dataset_id, bale, confirmed, evidence, ledger_seq, actor_id):
    conn.execute(
        """INSERT INTO bale_corrections(id,dataset_id,bale,confirmed,evidence,ledger_seq,posted_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (correction_id, dataset_id, bale, confirmed, evidence, ledger_seq, actor_id),
    )
    return conn.execute(f"{CORRECTION} WHERE c.id=%s", (correction_id,)).fetchone()


def draws_for(conn, dataset_id):
    return conn.execute(
        "SELECT * FROM basis_draws WHERE dataset_id=%s ORDER BY ledger_seq",
        (dataset_id,),
    ).fetchall()


def latest_draw(conn, run_id):
    return conn.execute(
        "SELECT * FROM basis_draws WHERE run_id=%s ORDER BY ledger_seq DESC LIMIT 1",
        (run_id,),
    ).fetchone()


def draw_by_id(conn, draw_id):
    return conn.execute(
        "SELECT * FROM basis_draws WHERE id=%s", (draw_id,),
    ).fetchone()


def insert_draw(conn, draw_id, run_id, dataset_id, shift, ledger_seq, snapshot, actor_id):
    return conn.execute(
        """INSERT INTO basis_draws(id,run_id,dataset_id,shift,ledger_seq,snapshot,drawn_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (draw_id, run_id, dataset_id, shift, ledger_seq, Jsonb(snapshot), actor_id),
    ).fetchone()

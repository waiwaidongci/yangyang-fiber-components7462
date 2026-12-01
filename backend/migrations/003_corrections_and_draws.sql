-- Late bale corrections and basis draws share one append-only ledger so that
-- a correction and a draw that race each other are ordered by when they were
-- posted, not by wall clock.
CREATE TABLE ledger_entries (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('correction','draw')),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    run_id uuid REFERENCES runs(id),
    actor_id uuid REFERENCES users(id),
    details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ledger_dataset ON ledger_entries (dataset_id, seq);

-- A correction that confirms a bale was mis-bagged (串样) puts the dataset's
-- basis on hold for new shifts. The evidence is kept so handoff can re-read it.
CREATE TABLE bale_corrections (
    id uuid PRIMARY KEY,
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    bale text NOT NULL,
    confirmed boolean NOT NULL,
    evidence text NOT NULL CHECK (char_length(evidence) BETWEEN 8 AND 600),
    ledger_seq bigint NOT NULL UNIQUE REFERENCES ledger_entries(seq),
    posted_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX bale_corrections_dataset ON bale_corrections (dataset_id, ledger_seq DESC);

-- A shift draws a released basis. The snapshot freezes the original basis and
-- its blind-validation evidence so the shift can hand off even after a later
-- correction puts the basis on hold.
CREATE TABLE basis_draws (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    shift text NOT NULL,
    ledger_seq bigint NOT NULL UNIQUE REFERENCES ledger_entries(seq),
    snapshot jsonb NOT NULL,
    drawn_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX basis_draws_run ON basis_draws (run_id, created_at DESC);
CREATE INDEX basis_draws_dataset ON basis_draws (dataset_id, ledger_seq DESC);

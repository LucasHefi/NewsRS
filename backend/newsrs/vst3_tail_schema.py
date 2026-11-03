"""Schema additions for the selected offline effect tail."""

STATEMENTS = (
    'ALTER TABLE vst3_derivations ADD COLUMN tail_seconds INTEGER NOT NULL DEFAULT 0 CHECK (tail_seconds BETWEEN 0 AND 10)',
    'ALTER TABLE vst3_publications ADD COLUMN tail_seconds INTEGER NOT NULL DEFAULT 0 CHECK (tail_seconds BETWEEN 0 AND 10)',
)

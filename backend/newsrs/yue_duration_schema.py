"""Shared migration/restore statement for YuE2 length preference."""
STATEMENT = "ALTER TABLE generation_jobs ADD COLUMN prevent_early_end BOOLEAN NOT NULL DEFAULT 0 CHECK (prevent_early_end IN (0,1))"

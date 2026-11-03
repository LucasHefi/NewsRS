"""Shared schema changes for auditable offline VST3 parameter values."""

STATEMENTS = (
    "ALTER TABLE vst3_derivations ADD COLUMN parameters_json TEXT NOT NULL DEFAULT '[]' CHECK (length(parameters_json) <= 8192)",
    "ALTER TABLE vst3_publications ADD COLUMN parameters_json TEXT NOT NULL DEFAULT '[]' CHECK (length(parameters_json) <= 8192)",
)

"""Shared DDL for persistent player rules, including backup restoration."""
STATEMENT = '''CREATE TABLE playlist_rules (
    id VARCHAR(16) NOT NULL PRIMARY KEY CHECK (id = 'main'),
    repeat BOOLEAN NOT NULL CHECK (repeat IN (0, 1)),
    skip_invalid BOOLEAN NOT NULL CHECK (skip_invalid IN (0, 1)),
    revision INTEGER NOT NULL CHECK (revision > 0)
)'''

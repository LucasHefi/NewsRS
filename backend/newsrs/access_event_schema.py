"""Small append-only-by-application journal for the optional shared login."""
STATEMENTS = (
    """CREATE TABLE access_events (
        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT CHECK (id BETWEEN 1 AND 9007199254740991),
        created_at TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('login_accepted','login_rejected','login_limited','login_error','logout')),
        session_ref TEXT,
        CHECK ((action IN ('login_accepted','logout') AND session_ref IS NOT NULL)
            OR (action IN ('login_rejected','login_limited','login_error') AND session_ref IS NULL)),
        CHECK (session_ref IS NULL OR (length(session_ref)=32 AND session_ref NOT GLOB '*[^0-9a-f]*'))
    )""",
)

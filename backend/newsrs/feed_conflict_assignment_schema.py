"""Immutable editorial assignments of a captured RSS observation."""
from hashlib import sha256
import json


def assignment_guard(snapshot):
    guarded = {'item': snapshot['item'], 'batch_peers': snapshot.get('batch_peers'),
               'candidates': sorted((c['id'], c['revision_id']) for c in snapshot['candidates'])}
    return sha256(json.dumps(guarded, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':')).encode('utf-8')).hexdigest()


def creation_guard(snapshot):
    # A newly created article changes the peer group's match reasons. The
    # exact observation and the sole matching article revision are stable;
    # other observations remain independent conflicts and are not approved.
    guarded = {'kind': 'created', 'item': snapshot['item'],
               'candidates': sorted((c['id'], c['revision_id']) for c in snapshot['candidates'])}
    return sha256(json.dumps(guarded, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':')).encode('utf-8')).hexdigest()


STATEMENTS = (
    '''CREATE TABLE feed_conflict_assignments (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        conflict_id VARCHAR(36) NOT NULL,
        article_id VARCHAR(36) NOT NULL,
        previous_revision_id VARCHAR(36) NOT NULL,
        result_revision_id VARCHAR(36) NOT NULL,
        guard_fingerprint VARCHAR(64) NOT NULL CHECK (length(guard_fingerprint)=64 AND guard_fingerprint NOT GLOB '*[^0-9a-f]*'),
        created_at VARCHAR(32) NOT NULL,
        FOREIGN KEY (conflict_id) REFERENCES feed_conflict_records(id) ON DELETE RESTRICT,
        FOREIGN KEY (article_id) REFERENCES articles(id) ON DELETE RESTRICT,
        FOREIGN KEY (previous_revision_id) REFERENCES article_revisions(id) ON DELETE RESTRICT,
        FOREIGN KEY (result_revision_id) REFERENCES article_revisions(id) ON DELETE RESTRICT
    )''',
    '''CREATE INDEX ix_feed_conflict_assignments_guard ON feed_conflict_assignments (guard_fingerprint)''',
    '''ALTER TABLE feed_conflict_records ADD COLUMN active_assignment_id VARCHAR(36)''',
    '''CREATE TRIGGER feed_conflict_assignments_valid_provenance
       BEFORE INSERT ON feed_conflict_assignments WHEN NOT EXISTS (
           SELECT 1 FROM feed_conflict_records c JOIN articles a ON a.feed_id=c.feed_id
           JOIN article_revisions p ON p.article_id=a.id JOIN article_revisions n ON n.article_id=a.id
           WHERE c.id=NEW.conflict_id AND a.id=NEW.article_id
             AND p.id=NEW.previous_revision_id AND n.id=NEW.result_revision_id)
       BEGIN SELECT RAISE(ABORT, 'invalid feed assignment provenance'); END''',
    '''CREATE TRIGGER feed_conflict_records_assignment_insert
       BEFORE INSERT ON feed_conflict_records WHEN NEW.active_assignment_id IS NOT NULL
       BEGIN SELECT RAISE(ABORT, 'assignment must follow conflict creation'); END''',
    '''CREATE TRIGGER feed_conflict_records_valid_assignment
       BEFORE UPDATE OF active_assignment_id,ignored_at ON feed_conflict_records
       WHEN NEW.active_assignment_id IS NOT NULL AND (NEW.ignored_at IS NULL OR NOT EXISTS (
           SELECT 1 FROM feed_conflict_assignments a WHERE a.id=NEW.active_assignment_id AND a.conflict_id=NEW.id))
       BEGIN SELECT RAISE(ABORT, 'invalid active feed assignment'); END''',
    '''CREATE TRIGGER feed_conflict_assignments_no_update BEFORE UPDATE ON feed_conflict_assignments
       BEGIN SELECT RAISE(ABORT, 'feed conflict assignments are immutable'); END''',
    '''CREATE TRIGGER feed_conflict_assignments_no_delete BEFORE DELETE ON feed_conflict_assignments
       BEGIN SELECT RAISE(ABORT, 'feed conflict assignments are immutable'); END''',
)

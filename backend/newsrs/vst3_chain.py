"""Bounded provenance and approval checks for offline VST3 copies."""
from newsrs.models import GenerationJob, MusicArtifact, Vst3Derivation

MAX_EFFECTS = 4


def trace(session, job, latest_decision=None):
    """Return effect records in application order, or None for invalid ancestry.

    When supplied, latest_decision additionally checks each recorded approval.
    Traversal remains bounded even for malformed local or restored data.
    """
    if job is None:
        return None
    seen = set()
    result = []
    lyric_id = job.lyric_revision_id
    while True:
        if job.id in seen or job.status != 'succeeded' or not job.result_id or job.lyric_revision_id != lyric_id:
            return None
        seen.add(job.id)
        artifact = session.get(MusicArtifact, job.result_id)
        if artifact is None or artifact.job_id != job.id:
            return None
        derivation = session.get(Vst3Derivation, artifact.id)
        if job.engine != 'vst3':
            return list(reversed(result)) if derivation is None else None
        if len(result) >= MAX_EFFECTS or derivation is None:
            return None
        result.append(derivation)
        parent = session.get(MusicArtifact, derivation.source_artifact_id)
        if parent is None or parent.id == artifact.id or parent.sha256 != derivation.source_sha256:
            return None
        if latest_decision is not None:
            decision = latest_decision(session, parent.id)
            if decision is None or decision.decision != 'approved' or decision.sequence != derivation.source_decision_sequence:
                return None
        job = session.get(GenerationJob, parent.job_id)
        if job is None or job.result_id != parent.id:
            return None


def approved_depth(session, job, latest_decision):
    records = trace(session, job, latest_decision)
    return None if records is None else len(records)

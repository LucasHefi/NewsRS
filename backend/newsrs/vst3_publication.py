"""Durable, explicitly recoverable publication of offline VST3 renders.

The database record is a local recovery aid, not a cryptographic attestation
of plugin behavior. Recovery never approves a track or starts playback.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import wave

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.models import GenerationJob, GenerationJobEvent, MusicArtifact, Vst3Derivation, Vst3Publication, utc_now
from newsrs.vst3_parameters import decode_parameters
from newsrs.vst3_chain import MAX_EFFECTS, approved_depth
from newsrs.playlist import _valid_source
from newsrs.music_encoding import audio_name
from newsrs.tracks import _canonical, _latest_decision, _open_artifact, _track

MAX_BYTES = 48_000 * 600 * 4 + 1024 * 1024


def stat_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def approved_source(session, artifact_id, expected_sequence):
    artifact, job = _track(session, artifact_id)
    decision = _latest_decision(session, artifact.id)
    source_current, lyric_current = _valid_source(session, job)
    if (decision is None or decision.decision != 'approved' or decision.sequence != expected_sequence
            or not source_current or not lyric_current):
        raise HTTPException(409, 'Skladba, její text nebo zdroj už nejsou aktuálně schválené.')
    return artifact, (artifact.id, artifact.sha256, artifact.size_bytes, job.id, job.lyric_revision_id, decision.sequence)


def _private_root():
    if not sys.platform.startswith('linux'):
        raise HTTPException(409, 'Obnova VST3 je zatím dostupná pouze na Linuxu.')
    try:
        root = default_database_path().parent.resolve(strict=True)
        info = root.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError('unsafe root')
        return root
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(409, 'Datovou složku nelze bezpečně otevřít.') from None


@contextmanager
def publication_lock():
    root = _private_root()
    import fcntl
    try:
        fd = os.open(root / '.vst3-publication.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError:
        raise HTTPException(409, 'Zámek VST3 zpracování nelze bezpečně otevřít.') from None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1):
            raise HTTPException(409, 'Zámek VST3 zpracování není bezpečný.')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise HTTPException(409, 'Jiné uložení nebo obnova VST3 právě probíhá.') from None
        yield
    finally:
        os.close(fd)


def lock_is_busy():
    root = _private_root()
    import fcntl
    try:
        fd = os.open(root / '.vst3-publication.lock', os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    except OSError:
        raise HTTPException(409, 'Zámek VST3 zpracování nelze ověřit.') from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise HTTPException(409, 'Zámek VST3 zpracování není bezpečný.')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True
    finally:
        os.close(fd)


def folder_fd():
    try:
        fd = os.open(_private_root() / 'music-artifacts', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            os.close(fd); raise OSError('unsafe folder')
        return fd
    except OSError:
        raise HTTPException(409, 'Složku skladeb nelze bezpečně otevřít.') from None


def pending_row(session: Session, request_id: str):
    return session.get(Vst3Publication, request_id)


def row_fields(row):
    return tuple(getattr(row, name) for name in ('request_id','artifact_id','source_artifact_id','source_decision_sequence',
        'source_sha256','snapshot_signature','class_id','parameters_json','tail_seconds','clipped_samples','latency_samples','output_sha256','size_bytes','frames'))


def valid_row(row):
    try: decode_parameters(row.parameters_json)
    except (TypeError, ValueError): return False
    return (all(_canonical(value) for value in (row.request_id,row.artifact_id,row.source_artifact_id))
        and row.artifact_id != row.source_artifact_id and type(row.source_decision_sequence) is int and row.source_decision_sequence > 0
        and all(isinstance(value,str) and re.fullmatch(r'[0-9a-f]{64}',value) for value in (row.source_sha256,row.snapshot_signature,row.output_sha256))
        and isinstance(row.class_id,str) and re.fullmatch(r'[0-9A-F]{32}',row.class_id) is not None
        and type(row.tail_seconds) is int and 0 <= row.tail_seconds <= 10
        and type(row.frames) is int and 1 <= row.frames <= 48_000 * 600
        and type(row.size_bytes) is int and 1 <= row.size_bytes <= MAX_BYTES
        and type(row.clipped_samples) is int and 0 <= row.clipped_samples <= row.frames * 2
        and type(row.latency_samples) is int and 0 <= row.latency_samples <= 480000)


def _names(row):
    if not valid_row(row):
        raise HTTPException(409, 'Záznam VST3 uložení není platný.')
    return f'.vst3-{row.request_id}.tmp', f'{row.artifact_id}.wav'


def _info(folder, name):
    try:
        return os.stat(name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _private_file(info):
    return bool(info and stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077 and info.st_nlink in (1, 2))


def _matching_links(stage, final):
    if stage and final:
        return (_private_file(stage) and _private_file(final) and
                (stage.st_dev,stage.st_ino,stage.st_nlink) == (final.st_dev,final.st_ino,2))
    only = stage or final
    return _private_file(only) and only.st_nlink == 1


def candidate_state(session: Session, row: Vst3Publication, *, busy=False):
    if not valid_row(row): return 'needs_review'
    source = session.get(MusicArtifact, row.source_artifact_id)
    if source is None or row.frames != source.frames + row.tail_seconds * 48000:
        return 'needs_review'
    if busy: return 'busy'
    try:
        folder = folder_fd()
    except HTTPException:
        return 'needs_review'
    try:
        stage_name, final_name = _names(row)
        stage, final = _info(folder, stage_name), _info(folder, final_name)
        committed = session.scalar(select(Vst3Derivation).where(Vst3Derivation.request_id == row.request_id))
        if committed:
            return 'committed' if _matching_links(stage, final) and final and final.st_size == row.size_bytes else 'needs_review'
        if not stage and not final: return 'missing'
        candidate = stage or final
        if _matching_links(stage,final) and candidate.st_size == row.size_bytes:
            return 'candidate'
        return 'needs_review'
    except OSError:
        return 'needs_review'
    finally:
        os.close(folder)


def _open_checked(folder, row):
    stage_name, final_name = _names(row)
    stage, final = _info(folder,stage_name), _info(folder,final_name)
    if not _matching_links(stage, final):
        raise HTTPException(409, 'Soubory uložení vyžadují ruční kontrolu.')
    name = stage_name if stage else final_name
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        before = os.fstat(fd)
        if not _private_file(before) or before.st_size != row.size_bytes:
            raise HTTPException(409, 'Velikost nebo oprávnění souboru nesouhlasí.')
        digest = hashlib.sha256(); remaining = before.st_size
        while remaining:
            block = os.read(fd, min(1024 * 1024, remaining))
            if not block: raise HTTPException(409, 'Soubor je neúplný.')
            digest.update(block); remaining -= len(block)
        if os.read(fd, 1) or digest.hexdigest() != row.output_sha256 or stat_identity(os.fstat(fd)) != stat_identity(before):
            raise HTTPException(409, 'Otisk nebo obsah souboru nesouhlasí.')
        os.lseek(fd,0,os.SEEK_SET)
        with os.fdopen(os.dup(fd),'rb') as source, wave.open(source,'rb') as reader:
            if ((reader.getnchannels(),reader.getsampwidth(),reader.getframerate(),reader.getcomptype()) != (2,2,48000,'NONE')
                    or reader.getnframes() != row.frames):
                raise HTTPException(409, 'Zvuk nemá očekávaný formát.')
            remaining = row.frames
            while remaining:
                block = reader.readframes(min(16384,remaining))
                if not block or len(block) % 4: raise HTTPException(409, 'Zvuk je neúplný.')
                remaining -= len(block)//4
        named = _info(folder,name)
        if named is None or stat_identity(named) != stat_identity(before) or stat_identity(os.fstat(fd)) != stat_identity(before):
            raise HTTPException(409, 'Soubor se během kontroly změnil.')
        return fd, before, bool(stage), bool(final)
    except (OSError, wave.Error, EOFError, ValueError):
        if 'fd' in locals(): os.close(fd)
        raise HTTPException(409, 'Zvukový soubor nelze bezpečně ověřit.') from None
    except Exception:
        if 'fd' in locals(): os.close(fd)
        raise


def _same_committed(session, pending, existing):
    artifact = session.get(MusicArtifact, existing.artifact_id)
    source = session.get(MusicArtifact, existing.source_artifact_id)
    return bool(artifact and source and pending.frames == source.frames + pending.tail_seconds * 48000
        and existing.artifact_id == pending.artifact_id and existing.source_artifact_id == pending.source_artifact_id
        and existing.source_decision_sequence == pending.source_decision_sequence and existing.source_sha256 == pending.source_sha256
        and existing.snapshot_signature == pending.snapshot_signature and existing.class_id == pending.class_id and existing.parameters_json == pending.parameters_json
        and existing.tail_seconds == pending.tail_seconds
        and existing.clipped_samples == pending.clipped_samples and existing.latency_samples == pending.latency_samples
        and artifact.sha256 == pending.output_sha256 and artifact.size_bytes == pending.size_bytes and artifact.frames == pending.frames)


def _cleanup_committed(session, row, folder):
    """Remove only our matching staging link after the database commit."""
    existing = session.scalar(select(Vst3Derivation).where(Vst3Derivation.request_id == row.request_id))
    if not existing or not _same_committed(session,row,existing):
        raise HTTPException(409, 'Dokončená skladba neodpovídá záznamu uložení.')
    fd, _, has_stage, has_final = _open_checked(folder,row)
    os.close(fd)
    if not has_final: raise HTTPException(409, 'Dokončený zvukový soubor chybí.')
    stage_name, _ = _names(row)
    if has_stage:
        os.unlink(stage_name, dir_fd=folder)
        os.fsync(folder)
    session.delete(row); session.commit()


def publish(session: Session, request_id: str, *, recovered: bool):
    """Verify a durable pending record and publish its bytes as a new draft.

    Caller must hold publication_lock. A pending record is kept through the
    commit and removed only after the matching staging link has been removed.
    """
    row = pending_row(session,request_id)
    if row is None or not valid_row(row): raise HTTPException(404, 'Záznam uložení nebyl nalezen.')
    expected_row = row_fields(row)
    folder = folder_fd(); audio_fd = source_fd = None
    created_final = commit_started = False
    try:
        audio_fd, audio_info, has_stage, has_final = _open_checked(folder,row)
        existing = session.scalar(select(Vst3Derivation).where(Vst3Derivation.request_id == request_id))
        if existing:
            if not _same_committed(session,row,existing): raise HTTPException(409, 'Uložená skladba neodpovídá záznamu.')
            artifact_id=existing.artifact_id
            _cleanup_committed(session,row,folder)
            return {'artifact_id':artifact_id,'request_id':request_id,'state':'saved','recovered':False}
        if session.get(MusicArtifact,row.artifact_id) or session.get(GenerationJob,row.artifact_id):
            raise HTTPException(409, 'Identifikátor výsledku již používá jiná skladba.')
        original, expected_source = approved_source(session,row.source_artifact_id,row.source_decision_sequence)
        parent = session.get(GenerationJob,original.job_id)
        depth = approved_depth(session, parent, _latest_decision) if parent else None
        if (depth is None or depth >= MAX_EFFECTS or original.sha256 != row.source_sha256
                or row.frames != original.frames + row.tail_seconds * 48000):
            raise HTTPException(409, 'Původní skladba neodpovídá záznamu uložení.')
        source_fd = _open_artifact(original); before = stat_identity(os.fstat(source_fd))
        session.rollback(); session.execute(text('BEGIN IMMEDIATE'))
        row = pending_row(session,request_id)
        if row is None or row_fields(row) != expected_row:
            raise HTTPException(409, 'Záznam uložení se změnil.')
        original, actual_source = approved_source(session,row.source_artifact_id,row.source_decision_sequence)
        parent = session.get(GenerationJob,original.job_id)
        depth = approved_depth(session, parent, _latest_decision) if parent else None
        if (actual_source != expected_source or depth is None or depth >= MAX_EFFECTS or original.sha256 != row.source_sha256
                or row.frames != original.frames + row.tail_seconds * 48000):
            raise HTTPException(409, 'Původní skladba se změnila.')
        source_path = os.stat(audio_name(original.id, original.audio_format),dir_fd=folder,follow_symlinks=False)
        if stat_identity(os.fstat(source_fd)) != before or (source_path.st_dev,source_path.st_ino) != before[:2]:
            raise HTTPException(409, 'Původní skladba se během kontroly změnila.')
        stage_name, final_name = _names(row)
        stage, final = _info(folder,stage_name), _info(folder,final_name)
        named_audio = stage if has_stage else final
        if (not _matching_links(stage,final) or named_audio is None
                or stat_identity(named_audio) != stat_identity(audio_info)
                or stat_identity(os.fstat(audio_fd)) != stat_identity(audio_info)):
            raise HTTPException(409, 'Zvukový soubor se během kontroly změnil.')
        if not has_final:
            if not has_stage: raise HTTPException(409, 'Zvukový soubor chybí.')
            os.link(stage_name,final_name,src_dir_fd=folder,dst_dir_fd=folder,follow_symlinks=False)
            created_final = True
        now=utc_now()
        fingerprint=hashlib.sha256(json.dumps({'source':original.id,'decision':row.source_decision_sequence,
            'class':row.class_id,'snapshot':row.snapshot_signature,'parameters':decode_parameters(row.parameters_json),
            'tail_seconds':row.tail_seconds},sort_keys=True,separators=(',',':')).encode()).hexdigest()
        job=GenerationJob(id=row.artifact_id,idempotency_key='vst3_'+row.request_id,request_hash=fingerprint,
            lyric_revision_id=parent.lyric_revision_id,engine='vst3',model='VST3/'+row.class_id,style='',steps=1,
            duration_seconds=parent.duration_seconds,seed=0,status='succeeded',attempt=1,max_attempts=1,
            progress=1.0,result_id=row.artifact_id,created_at=now,updated_at=now)
        session.add(job);session.flush()
        session.add(MusicArtifact(id=row.artifact_id,job_id=row.artifact_id,sha256=row.output_sha256,size_bytes=row.size_bytes,
            frames=row.frames,sample_rate=48000,channels=2,sample_width=2,created_at=now));session.flush()
        session.add(Vst3Derivation(artifact_id=row.artifact_id,request_id=row.request_id,source_artifact_id=original.id,
            source_decision_sequence=row.source_decision_sequence,source_sha256=row.source_sha256,snapshot_signature=row.snapshot_signature,
            class_id=row.class_id,parameters_json=row.parameters_json,tail_seconds=row.tail_seconds,clipped_samples=row.clipped_samples,latency_samples=row.latency_samples,created_at=now))
        session.add(GenerationJobEvent(job_id=row.artifact_id,sequence=1,event='vst3_recovered' if recovered else 'vst3_rendered',attempt=1,created_at=now))
        session.flush()
        source_path = os.stat(audio_name(original.id, original.audio_format),dir_fd=folder,follow_symlinks=False)
        if stat_identity(os.fstat(source_fd)) != before or (source_path.st_dev,source_path.st_ino) != before[:2]:
            raise HTTPException(409, 'Původní skladba se během uložení změnila.')
        linked_audio = os.stat(final_name,dir_fd=folder,follow_symlinks=False)
        after_audio = os.fstat(audio_fd)
        if ((after_audio.st_dev,after_audio.st_ino,after_audio.st_size,after_audio.st_mtime_ns) !=
                (audio_info.st_dev,audio_info.st_ino,audio_info.st_size,audio_info.st_mtime_ns)
                or (linked_audio.st_dev,linked_audio.st_ino) != (audio_info.st_dev,audio_info.st_ino)):
            raise HTTPException(409, 'Zpracovaný zvuk se během uložení změnil.')
        os.fsync(folder)
        artifact_id=row.artifact_id
        commit_started=True;session.commit()
        # Cleanup is safe to repeat after a crash; a failure leaves the record
        # visible for explicit recovery instead of removing unknown data.
        try:
            row=pending_row(session,request_id)
            if row: _cleanup_committed(session,row,folder)
        except (HTTPException,OSError):
            session.rollback()
        return {'artifact_id':artifact_id,'request_id':request_id,'state':'saved','recovered':recovered}
    except Exception:
        session.rollback()
        if created_final and not commit_started:
            try:
                current=_info(folder,final_name)
                if current and (current.st_dev,current.st_ino)==(audio_info.st_dev,audio_info.st_ino):
                    os.unlink(final_name,dir_fd=folder)
            except OSError: pass
        raise
    finally:
        if audio_fd is not None: os.close(audio_fd)
        if source_fd is not None: os.close(source_fd)
        os.close(folder)


def discard(session: Session, request_id: str):
    """Discard only files tied to an explicitly selected pending record.

    Caller must hold the publication lock. Completed artifacts are retained.
    """
    row = pending_row(session,request_id)
    if row is None or not valid_row(row): raise HTTPException(404, 'Záznam uložení nebyl nalezen.')
    expected = row_fields(row)
    existing = session.scalar(select(Vst3Derivation).where(Vst3Derivation.request_id == request_id))
    if existing:
        return publish(session, request_id, recovered=False)
    if session.get(MusicArtifact,row.artifact_id) or session.get(GenerationJob,row.artifact_id):
        raise HTTPException(409, 'Identifikátor výsledku používá jiná skladba; vyžaduje ruční kontrolu.')
    folder = folder_fd()
    try:
        stage_name,final_name = _names(row)
        stage,final = _info(folder,stage_name),_info(folder,final_name)
        if final:
            # A final-named file is removed only after full hash and WAV checks.
            fd,_,_,_ = _open_checked(folder,row)
            os.close(fd)
        elif stage and (not _private_file(stage) or stage.st_nlink != 1):
            raise HTTPException(409, 'Dočasný soubor vyžaduje ruční kontrolu.')
        session.rollback();session.execute(text('BEGIN IMMEDIATE'))
        row=pending_row(session,request_id)
        if row is None or row_fields(row) != expected:
            raise HTTPException(409, 'Záznam uložení se změnil.')
        if (session.scalar(select(Vst3Derivation).where(Vst3Derivation.request_id == request_id)) or
                session.get(MusicArtifact,row.artifact_id) or session.get(GenerationJob,row.artifact_id)):
            raise HTTPException(409, 'Výsledek byl mezitím uložen; obnovte stav.')
        current_stage,current_final=_info(folder,stage_name),_info(folder,final_name)
        def same(a,b):
            return a is None and b is None or bool(a and b and stat_identity(a)==stat_identity(b) and a.st_nlink==b.st_nlink)
        if not same(stage,current_stage) or not same(final,current_final):
            raise HTTPException(409, 'Soubory se mezitím změnily.')
        if final: os.unlink(final_name,dir_fd=folder)
        if stage: os.unlink(stage_name,dir_fd=folder)
        if final or stage: os.fsync(folder)
        session.delete(row);session.commit()
        return {'request_id':request_id,'state':'discarded'}
    except Exception:
        session.rollback();raise
    finally:
        os.close(folder)

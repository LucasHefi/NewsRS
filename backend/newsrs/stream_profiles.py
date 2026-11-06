"""Offline stream profile drafts. No OBS or network operations are performed."""
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from math import gcd
import json
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.prompts import clean_text

router = APIRouter(prefix='/api/v1/stream-profiles', tags=['stream-profiles'])
CHECKED = date(2026, 11, 2)
SOURCES = {
    'youtube': 'https://support.google.com/youtube/answer/2853702?hl=en',
    'kick': 'https://help.kick.com/en/articles/14994318-obs-or-streamlabs-not-connecting-to-kick',
}
# YouTube's dated recommendations for standard SDR ingest; not hard limits.
YOUTUBE_VIDEO_KBPS = {
    ('h264', 1280, 720, 30): 8000, ('h264', 1280, 720, 60): 8000,
    ('h264', 1920, 1080, 30): 14000, ('h264', 1920, 1080, 60): 17000,
    **{(codec, 1280, 720, fps): 6000 for codec in ('hevc', 'av1') for fps in (30, 60)},
    **{(codec, 1920, 1080, 30): 10000 for codec in ('hevc', 'av1')},
    **{(codec, 1920, 1080, 60): 12000 for codec in ('hevc', 'av1')},
}


class Draft(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    name: str = Field(min_length=1, max_length=100)
    account_label: str = Field(default='', max_length=100)
    platform: Literal['youtube', 'twitch', 'kick', 'custom']
    protocol: Literal['rtmp', 'rtmps'] = 'rtmps'
    width: int = Field(default=1280, ge=128, le=7680, multiple_of=2)
    height: int = Field(default=720, ge=128, le=4320, multiple_of=2)
    fps_numerator: int = Field(default=30, ge=1, le=120000)
    fps_denominator: int = Field(default=1, ge=1, le=1001)
    video_codec: Literal['h264', 'hevc', 'av1'] = 'h264'
    encoder: Literal['unknown', 'x264', 'nvenc', 'other'] = 'unknown'
    encoder_preset: Literal['automatic', 'fast', 'balanced', 'quality'] = 'balanced'
    color_space: Literal['rec709_sdr'] = 'rec709_sdr'
    rate_control: Literal['cbr', 'vbr'] = 'cbr'
    video_kbps: int = Field(default=6000, ge=100, le=100000)
    keyframe_seconds: int = Field(default=2, ge=1, le=10)
    audio_codec: Literal['aac', 'mp3', 'opus'] = 'aac'
    audio_kbps: int = Field(default=128, ge=32, le=512)
    audio_sample_rate: Literal[44100, 48000] = 44100
    audio_channels: Literal[1, 2] = 2
    audio_track: int = Field(default=1, ge=1, le=6)
    reserve_percent: int = Field(default=20, ge=0, le=100)
    measured_upload_kbps: int | None = Field(default=None, ge=1, le=10000000)
    measured_at: str | None = Field(default=None, max_length=40)

    @field_validator('name')
    @classmethod
    def validate_name(cls, value):
        return clean_text(value)

    @field_validator('account_label')
    @classmethod
    def validate_label(cls, value):
        if not value:
            return ''
        return clean_text(value)

    @field_validator('measured_at')
    @classmethod
    def validate_date(cls, value):
        if value is None:
            return value
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError
        except ValueError:
            raise ValueError('Čas měření musí obsahovat časovou zónu.') from None
        return parsed.astimezone(timezone.utc).isoformat()

    @model_validator(mode='after')
    def validate_combination(self):
        if self.fps_numerator > 120 * self.fps_denominator:
            raise ValueError('Snímková frekvence překračuje rozsah editoru.')
        if (self.measured_upload_kbps is None) != (self.measured_at is None):
            raise ValueError('U měření uveďte hodnotu i čas.')
        return self


class UpdateDraft(Draft):
    expected_revision: int = Field(ge=1, le=1000000)


def inspect_draft(draft: Draft, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    age_days = max(0, (now.date() - CHECKED).days)
    future_catalog = now.date() < CHECKED
    stale = age_days > 90 or future_catalog
    issues = []
    platform_source = SOURCES.get(draft.platform)

    def add(code, severity, message, source=None):
        issues.append({'code': code, 'severity': severity, 'message': message, 'source': source})

    def rule(code, message):
        add(code, 'unknown' if stale else 'unsupported', ('Zastaralý podklad: ' if stale else '') + message, platform_source)

    if stale and platform_source:
        add('catalog_stale', 'unknown', 'Datum podkladů neodpovídá aktuálnímu času nebo jsou podklady starší než 90 dní; zkontrolujte aktuální pravidla.', platform_source)
    fps = Fraction(draft.fps_numerator, draft.fps_denominator)
    if draft.platform == 'kick':
        if draft.video_codec != 'h264': rule('kick_codec', 'Kick uvádí pouze H.264.')
        if draft.rate_control != 'cbr': rule('kick_rate', 'Kick uvádí pouze CBR.')
        if fps > 60: rule('kick_fps', 'Kick uvádí nejvýše 60 snímků za sekundu.')
        if draft.width >= draft.height and (draft.width > 1920 or draft.height > 1080):
            rule('kick_resolution', 'Kick uvádí nejvýše 1920 × 1080 pro běžný obraz na šířku.')
        elif draft.height > draft.width:
            add('kick_portrait', 'unknown', 'Podpora rozměrů obrazu na výšku nebyla ověřena.', platform_source)
        if draft.audio_channels != 2: rule('kick_audio_channels', 'Kick uvádí stereo audio.')
        if draft.video_kbps > 8000:
            rule('kick_video_bitrate_exceeds_limit', 'Samotný datový tok videa překračuje 8 000 kb/s uváděných službou Kick.')
        add('kick_bitrate_scope', 'unknown', 'Kick uvádí limit 8 000 kb/s, ale použitý zdroj neupřesňuje, zda jde o video nebo součet obrazu a zvuku.', platform_source)
    elif draft.platform == 'youtube':
        if fps > 60: rule('youtube_fps', 'YouTube v uvedeném podkladu pro RTMP(S) uvádí nejvýše 60 snímků za sekundu.')
        if draft.keyframe_seconds > 4: rule('youtube_keyframes', 'YouTube uvádí interval klíčových snímků nejvýše 4 sekundy.')
        elif draft.keyframe_seconds != 2: add('youtube_keyframes_recommendation', 'warning', 'YouTube doporučuje interval 2 sekundy.', platform_source)
        if draft.rate_control != 'cbr': add('youtube_rate_recommendation', 'warning', 'YouTube pro uvedený režim doporučuje CBR.', platform_source)
        if draft.audio_codec not in ('aac', 'mp3'):
            add('youtube_audio_codec', 'unknown', 'Uvedený podklad pro RTMP(S) uvádí AAC nebo MP3; zvolený kodek nebyl ověřen.', platform_source)
        recommended = YOUTUBE_VIDEO_KBPS.get((draft.video_codec, draft.width, draft.height, fps.numerator)) if fps.denominator == 1 else None
        if recommended is None:
            add('youtube_bitrate_unknown', 'unknown', 'Pro tuto kombinaci není v místním katalogu doporučený video bitrate.', platform_source)
        elif draft.video_kbps != recommended:
            add('youtube_bitrate_recommendation', 'warning', f'Datované doporučení YouTube pro video je {recommended} kb/s; zadaná hodnota je {draft.video_kbps} kb/s.', platform_source)
        if draft.audio_channels == 2 and (draft.audio_sample_rate != 44100 or draft.audio_kbps != 128):
            add('youtube_audio_recommendation', 'warning', 'YouTube pro stereo doporučuje 44,1 kHz a 128 kb/s.', platform_source)
    else:
        add('platform_unknown', 'unknown', 'Pravidla tohoto cíle nebo režimu účtu nejsou v místním katalogu ověřená.')
    add('encoder_unknown', 'unknown', 'Dostupnost vybraného enkodéru a jeho nastavení v OBS nebyly zjištěny.')
    add('account_unknown', 'unknown', 'Nastavení ani oprávnění konkrétního účtu platformy nejsou ověřena.')
    estimate = ((draft.video_kbps + draft.audio_kbps) * (100 + draft.reserve_percent) + 99) // 100
    if draft.measured_upload_kbps is None:
        add('upload_missing', 'warning', 'Chybí měření dostupné rychlosti odesílání; odhad není zárukou stability.')
    else:
        measured_at = datetime.fromisoformat(draft.measured_at)
        if measured_at > now + timedelta(minutes=5):
            add('upload_future', 'warning', 'Čas měření rychlosti je v budoucnosti.')
        elif now - measured_at > timedelta(hours=24):
            add('upload_stale', 'warning', 'Měření rychlosti je starší než 24 hodin a nemusí odpovídat současnému stavu.')
        if draft.measured_upload_kbps < estimate:
            add('upload_insufficient', 'warning', 'Zadaná rychlost odesílání je nižší než orientační potřebný upload.')
    ratio_gcd = gcd(draft.width, draft.height)
    return {'verdict': 'unsupported' if any(item['severity'] == 'unsupported' for item in issues) else 'unknown',
            'issues': issues, 'estimate_kbps': estimate, 'aspect_ratio': f'{draft.width // ratio_gcd}:{draft.height // ratio_gcd}',
            'fps': {'numerator': fps.numerator, 'denominator': fps.denominator},
            'catalog_checked': CHECKED.isoformat(), 'catalog_age_days': age_days, 'catalog_stale': stale,
            'obs': 'not_connected', 'applied': False}


def _view(row):
    return {'id': row['id'], 'revision': row['sequence'], 'created_at': row['created_at'],
            'updated_at': row['updated_at'], 'draft': Draft.model_validate_json(row['config_json']).model_dump()}


def _current(session: Session, profile_id: str):
    row = session.execute(text('''SELECT p.id, p.created_at, p.updated_at, r.sequence, r.config_json
        FROM stream_profiles p JOIN stream_profile_revisions r ON r.profile_id=p.id AND r.sequence=p.current_revision
        WHERE p.id=:id'''), {'id': profile_id}).mappings().first()
    if row is None: raise HTTPException(404, 'Profil nebyl nalezen.')
    return _view(row)


@router.get('/capabilities')
def capabilities():
    return {'obs': 'not_connected', 'encoders': 'unknown', 'platform_accounts': 'unknown',
            'catalog_checked': CHECKED.isoformat(), 'sources': SOURCES,
            'note': 'Návrhy se neaplikují v OBS a neověřují skutečné vysílání.'}


@router.post('/validate')
def validate(draft: Draft):
    return inspect_draft(draft)


@router.get('')
def list_profiles(limit: int = Query(ge=1, le=200, default=100), offset: int = Query(ge=0, le=1000000, default=0),
                  session: Session = Depends(session_for_request)):
    rows = session.execute(text('''SELECT p.id, p.created_at, p.updated_at, r.sequence, r.config_json
        FROM stream_profiles p JOIN stream_profile_revisions r ON r.profile_id=p.id AND r.sequence=p.current_revision
        ORDER BY p.updated_at DESC, p.id LIMIT :limit OFFSET :offset'''), {'limit': limit, 'offset': offset}).mappings()
    return [_view(row) for row in rows]


@router.post('', status_code=201)
def create_profile(draft: Draft, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    profile_id = str(uuid4()); now = datetime.now(timezone.utc).isoformat()
    serialized = json.dumps(draft.model_dump(), ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    session.execute(text('INSERT INTO stream_profiles (id, current_revision, created_at, updated_at) VALUES (:id,1,:now,:now)'), {'id': profile_id, 'now': now})
    session.execute(text('INSERT INTO stream_profile_revisions (profile_id, sequence, config_json, created_at) VALUES (:id,1,:config,:now)'), {'id': profile_id, 'config': serialized, 'now': now})
    result = _current(session, profile_id); session.commit(); return result


@router.put('/{profile_id}')
def update_profile(profile_id: str, data: UpdateDraft, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    previous = _current(session, profile_id)
    if previous['revision'] != data.expected_revision:
        raise HTTPException(409, 'Profil byl změněn. Načtěte aktuální verzi před dalším uložením.')
    now = datetime.now(timezone.utc).isoformat(); version = data.expected_revision + 1
    serialized = json.dumps(data.model_dump(exclude={'expected_revision'}), ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    session.execute(text('INSERT INTO stream_profile_revisions (profile_id, sequence, config_json, created_at) VALUES (:id,:version,:config,:now)'), {'id': profile_id, 'version': version, 'config': serialized, 'now': now})
    session.execute(text('UPDATE stream_profiles SET current_revision=:version, updated_at=:now WHERE id=:id'), {'id': profile_id, 'version': version, 'now': now})
    result = _current(session, profile_id); session.commit(); return result


@router.get('/{profile_id}/history')
def history(profile_id: str, session: Session = Depends(session_for_request)):
    _current(session, profile_id)
    rows = session.execute(text('''SELECT sequence, config_json, created_at FROM stream_profile_revisions
        WHERE profile_id=:id ORDER BY sequence DESC LIMIT 200'''), {'id': profile_id}).mappings()
    return [{'revision': row['sequence'], 'created_at': row['created_at'], 'draft': Draft.model_validate_json(row['config_json']).model_dump()} for row in rows]

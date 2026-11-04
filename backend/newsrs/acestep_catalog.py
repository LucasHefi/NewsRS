"""Explicitly configured, locally provisioned experimental ACE-Step model."""
import os
from pathlib import Path
import sys

from sqlalchemy import select
from newsrs.acestep_worker import AceRuntime, MODEL_ID, WEIGHTS
from newsrs import acestep_settings
from newsrs.models import ModelLicenseAcknowledgment

REPOSITORY = 'ACE-Step/Ace-Step1.5'
REVISION = '19671f406d603126926c1b7e2adc169acbcade22'
LICENSE_ID = 'mit-model-card'
MODEL_URL = f'https://huggingface.co/{REPOSITORY}/tree/{REVISION}'
LICENSE_URL = f'https://huggingface.co/{REPOSITORY}/blob/{REVISION}/README.md'


def license_acknowledged(session):
    return bool(session.scalar(select(ModelLicenseAcknowledgment.id).where(
        ModelLicenseAcknowledgment.repository == REPOSITORY, ModelLicenseAcknowledgment.revision == REVISION,
        ModelLicenseAcknowledgment.license_id == LICENSE_ID).limit(1)))


def configured_root():
    configured = os.environ.get('NEWSRS_ACESTEP_ROOT', '')
    if not configured:
        try: configured = acestep_settings.read()[0] or ''
        except acestep_settings.SettingsError: return None
    if (not configured or len(configured) > 4096
            or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in configured)):
        return None
    return configured if Path(configured).is_absolute() else None


def runtime_at_root(configured):
    """Cheap structural preflight; no source, model or dependency is trusted here."""
    if not sys.platform.startswith('linux') or not configured:
        return None
    root = Path(configured)
    if not root.is_absolute(): return None
    try:
        if not root.is_dir() or not (root/'.git').is_dir() or (root/'.git').is_symlink() or not (root/'.venv/bin/python').is_file(): return None
        if not all((root/'checkpoints'/name).is_file() for name in WEIGHTS): return None
    except OSError:
        return None
    return AceRuntime(root)


def selected_runtime():
    if not sys.platform.startswith('linux'):
        return None
    return runtime_at_root(configured_root())

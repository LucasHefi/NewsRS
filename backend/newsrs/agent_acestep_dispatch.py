"""Dispatch agent ACE-Step requests to the matching local UI process."""
import httpx
from fastapi import HTTPException
from newsrs import agent_acestep_journal as journal
from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port
from newsrs import acestep_settings

def call(function):
    try:return function()
    except (journal.JournalError,acestep_settings.SettingsError,ValueError,OSError):
        raise HTTPException(409,'Žádost nebo místní nastavení nelze ověřit.') from None

def dispatch(identifier):
    before=call(lambda:journal.get(identifier))
    if before.status in ('completed','uncertain','rejected'):return before
    tag=_dataset_tag()
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(300,connect=2)) as client:
            with client.stream('POST',f'/api/v1/agent-acestep-settings/requests/{identifier}/dispatch',json={'dataset_tag':tag},headers={'Accept-Encoding':'identity'}) as response:
                status=response.status_code
    except (httpx.HTTPError,ValueError,OSError):
        # Never assume a transport error means that the UI did not apply it.
        result=call(lambda:journal.get(identifier))
        if result.status in ('completed','uncertain'):return result
        raise HTTPException(503,'Výsledek předání není známý; ověřte stav žádosti.') from None
    result=call(lambda:journal.get(identifier))
    if result.status in ('completed','uncertain'):return result
    if status != 200:raise HTTPException(409,'Místní rozhraní žádost neprovedlo; ověřte její stav.')
    raise HTTPException(503,'Místní rozhraní nepotvrdilo výsledek; ověřte stav žádosti.')

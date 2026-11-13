"""Internal identity and cancellation guard for process-local manual transfers.

An external manager is never treated as an idle local manager or signalled by
this module.
"""
from threading import Lock
import os
import secrets
import sys
import time
from typing import Literal
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict, Field, model_validator

from newsrs import model_downloads
from newsrs.models_api import ModelId

_events = WeakKeyDictionary()
_identities_lock = Lock()


def _reset_after_fork():
    global _events,_identities_lock
    _events=WeakKeyDictionary();_identities_lock=Lock()


if hasattr(os,'register_at_fork'):
    os.register_at_fork(after_in_child=_reset_after_fork)


class Context(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['running','agent_managed','idle','external','unsupported']
    transfer_id:str|None=Field(pattern=r'^[0-9a-f]{32}$')
    operation:Literal['download','import']|None
    model:ModelId|None
    cancel_requested:bool|None
    observed_at:float=Field(ge=0,allow_inf_nan=False)

    @model_validator(mode='after')
    def coherent(self):
        values=(self.transfer_id,self.operation,self.model,self.cancel_requested)
        if self.state=='running' and any(value is None for value in values):raise ValueError('Neúplný stav.')
        if self.state!='running' and any(value is not None for value in values):raise ValueError('Neočekávaný stav.')
        return self


def _event_identity(event):
    with _identities_lock:
        result=_events.get(event)
        if result is None:
            result=secrets.token_hex(16);_events[event]=result
        return result


def snapshot(manager=None) -> Context:
    if not sys.platform.startswith('linux'):
        return Context(state='unsupported',transfer_id=None,operation=None,model=None,cancel_requested=None,observed_at=time.time())
    manager=manager or model_downloads.manager
    with manager._guard:
        running=bool(manager._thread and manager._thread.is_alive())
        if running and manager._agent_request is None:
            return Context(state='running',transfer_id=_event_identity(manager._cancel),operation=manager._operation,model=manager._model,
                           cancel_requested=manager._cancel.is_set(),observed_at=time.time())
        if running:
            # The existing agent journal is the authoritative interface for
            # agent-origin transfers; do not relabel them as manual.
            return Context(state='agent_managed',transfer_id=None,operation=None,model=None,cancel_requested=None,observed_at=time.time())
    state='external' if model_downloads._locked_by_other_instance() else 'idle'
    return Context(state=state,transfer_id=None,operation=None,model=None,cancel_requested=None,observed_at=time.time())


def cancel_if_current(transfer_id:str,operation:str,model:str,manager=None,*,deadline:float|None=None) -> str:
    if not sys.platform.startswith('linux'):return 'unsupported'
    manager=manager or model_downloads.manager
    with manager._guard:
        if ((deadline is not None and time.time()>=deadline) or not manager._thread or not manager._thread.is_alive() or manager._agent_request is not None
                or manager._operation!=operation or manager._model!=model or _event_identity(manager._cancel)!=transfer_id):
            return 'stale'
        if manager._cancel.is_set():return 'already_requested'
        manager._cancel.set()
        return 'requested'

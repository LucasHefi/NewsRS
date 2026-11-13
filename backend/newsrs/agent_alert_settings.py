"""Recoverable and version-fenced agent changes to alert settings."""
from datetime import datetime,timezone
import json
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from newsrs import alerts,obs_alert_history
from newsrs.alert_history import timestamp
from newsrs.music_styles import canonical_id

MAX_RECEIPTS=100000

class ThresholdChange(alerts.ThresholdInput):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    revision:int=Field(ge=0,lt=2147483647)
    _id=field_validator('request_id')(canonical_id)

class MonitorChange(obs_alert_history.SettingsInput):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    _id=field_validator('request_id')(canonical_id)

class ThresholdValues(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    disk_warning_mib:int=Field(ge=2,le=1048576)
    disk_critical_mib:int=Field(ge=1,le=1048575)
    gpu_warning_c:int=Field(ge=30,le=119)
    gpu_critical_c:int=Field(ge=31,le=120)
    @model_validator(mode='after')
    def ordered(self):
        if self.disk_critical_mib>=self.disk_warning_mib or self.gpu_warning_c>=self.gpu_critical_c:raise ValueError('Neplatné prahy.')
        return self
class MonitorValues(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    enabled:bool

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    kind:Literal['thresholds','obs_monitor']
    expected_revision:int=Field(ge=0,lt=2147483647)
    payload:ThresholdValues|MonitorValues
    result_revision:int=Field(ge=0,le=2147483647)
    changed:bool
    created_at:str
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def check(self):
        if timestamp(self.created_at)!=self.created_at or self.result_revision!=self.expected_revision+int(self.changed):raise ValueError('Neplatné potvrzení.')
        if self.kind=='thresholds' and (not isinstance(self.payload,ThresholdValues) or not self.changed):raise ValueError('Neplatné prahy.')
        if self.kind=='obs_monitor' and not isinstance(self.payload,MonitorValues):raise ValueError('Neplatné sledování OBS.')
        return self

def _row(session,identifier):return session.execute(text('SELECT * FROM agent_alert_settings_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):
    value=dict(row);value['payload']=json.loads(value.pop('payload_json'))
    if type(value['changed']) is not int or value['changed'] not in (0,1):raise ValueError('Neplatná změna.')
    value['changed']=bool(value['changed'])
    return Receipt.model_validate(value)
def lookup(identifier,session):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    return _view(row)

def _update(kind,identifier,expected,payload,session):
    encoded=json.dumps(payload,sort_keys=True,separators=(',',':'))
    session.execute(text('BEGIN IMMEDIATE'));old=_row(session,identifier)
    if old:
        if (old['kind'],old['expected_revision'],old['payload_json'])!=(kind,expected,encoded):raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    if session.execute(text('SELECT count(*) FROM agent_alert_settings_requests')).scalar_one()>=MAX_RECEIPTS:raise HTTPException(409,'Historie žádostí je plná.')
    if kind=='thresholds':
        result=alerts._set_thresholds_locked(alerts.ThresholdInput(revision=expected,**payload),session)
        changed=True
    else:
        result=obs_alert_history._settings_locked(obs_alert_history.SettingsInput(expected_revision=expected,**payload),session)
        changed=result['changed']
    session.execute(text('''INSERT INTO agent_alert_settings_requests(id,kind,expected_revision,payload_json,result_revision,changed,created_at)
        VALUES(:id,:kind,:expected,:payload,:result,:changed,:stamp)'''),{'id':identifier,'kind':kind,'expected':expected,'payload':encoded,
        'result':result['revision'],'changed':int(changed),'stamp':timestamp(datetime.now(timezone.utc).isoformat())})
    receipt=_view(_row(session,identifier));session.commit();return receipt

def change_thresholds(data,session):
    return _update('thresholds',data.request_id,data.revision,data.model_dump(exclude={'request_id','revision'}),session)
def change_monitor(data,session):
    return _update('obs_monitor',data.request_id,data.expected_revision,{'enabled':data.enabled},session)

def validate_backup(db):
    rows=db.execute('SELECT * FROM agent_alert_settings_requests LIMIT ?', (MAX_RECEIPTS+1,)).fetchall()
    if len(rows)>MAX_RECEIPTS:raise ValueError
    thresholds=db.execute('SELECT revision,disk_warning_mib,disk_critical_mib,gpu_warning_c,gpu_critical_c FROM alert_thresholds WHERE id=1').fetchone()
    monitor=db.execute('SELECT revision,enabled FROM obs_alert_monitor WHERE id=1').fetchone()
    for row in rows:
        item=_view(row)
        if row['payload_json']!=json.dumps(item.payload.model_dump(),sort_keys=True,separators=(',',':')):raise ValueError
        current=thresholds if item.kind=='thresholds' else monitor
        revision=current['revision'] if current else 0
        if item.result_revision>revision:raise ValueError
        if item.result_revision==revision:
            if item.kind=='thresholds':
                if not current or any(current[key]!=value for key,value in item.payload.model_dump().items()):raise ValueError
            elif (bool(current['enabled']) if current else False)!=item.payload.enabled:raise ValueError

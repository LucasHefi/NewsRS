"""Bounded, read-only counts of persisted agent requests awaiting review."""
from datetime import datetime,timezone
from fastapi import APIRouter,Depends,Response
from pydantic import BaseModel,ConfigDict,Field,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request

router=APIRouter(prefix='/api/v1',tags=['agent-review-summary'])
# Each entry is a fixed local table and corresponding UI section. Journals
# held by other processes are deliberately excluded; no names or content leak.
TABLES=(
 ('agent-review-heading','agent_track_reviews',None),('agent-article-heading','agent_article_requests',None),
 ('agent-lyric-heading','agent_lyric_review_requests',None),('agent-playlist-entry-heading','agent_playlist_entry_requests',None),
 ('agent-playlist-heading','agent_playlist_rule_requests',None),('agent-feed-updates','agent_feed_update_requests',None),
 ('agent-feed-rules','agent_feed_rule_requests',None),('agent-feed-deletes','agent_feed_delete_requests',None),
 ('agent-feed-conflicts','agent_feed_conflict_requests',None),('agent-opml','agent_opml_requests',None),
 ('agent-feed-refresh','agent_feed_refresh_requests','text'),('agent-local-start','agent_local_start_requests','real'),
 ('agent-local-control','agent_local_control_requests','real'),('agent-model-selection','agent_model_selection_requests',None),
 ('agent-model-license','agent_model_license_requests',None),('agent-scene-library','agent_scene_library_requests',None),
 ('agent-scene-heading','agent_scene_control_requests','text'),('agent-stream-heading','agent_stream_control_requests','text'),
 ('agent-obs-video-heading','agent_obs_video_requests','text'),('agent-obs-sync-heading','agent_obs_sync_requests','text'),
 ('agent-obs-vst-title','agent_obs_vst_requests','text'),
 ('agent-obs-scene-create-title','agent_obs_scene_create_requests','text'),
 ('agent-hls-title','agent_hls_control_requests','real'),('agent-visual-title','agent_visual_control_requests','real'),
 ('agent-visual-deletes','agent_visual_delete_requests',None),('agent-backup-cleanup','agent_backup_cleanup_requests',None),('agent-work-link-cleanup','agent_work_link_cleanup_requests',None),('agent-model-removal-title','agent_model_removal_requests','real'),
 ('agent-session-title','agent_session_requests','real'),('agent-provider-changes-title','agent_provider_change_requests','real'),
 ('agent-manual-transfer-title','agent_manual_transfer_cancel_requests','real'),('agent-partial-discard-title','agent_model_partial_discard_requests','real'),
 ('agent-engine-import-title','agent_engine_import_requests','real'),('agent-music-start','agent_music_start_requests','real'),
 ('agent-vst3-scan','agent_vst3_scan_requests','real'),('agent-vst3-render','agent_vst3_render_requests','real'),
 ('agent-vst3-preview','agent_vst3_preview_requests','real'),('agent-vst3-recovery','agent_vst3_recovery_requests','real'),
 ('agent-vst3-live-check-title','agent_vst3_live_check_requests','real'),('agent-vst3-snapshot-delete-title','agent_vst3_snapshot_delete_requests','real'),
)
KINDS=frozenset(item[0] for item in TABLES)
class Count(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    kind:str
    count:int=Field(ge=1,le=100000)
class Summary(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    observed_at:str
    coverage:str
    counts:list[Count]=Field(max_length=len(TABLES))
    @model_validator(mode='after')
    def check(self):
        if timestamp(self.observed_at)!=self.observed_at or self.coverage!='database_only' or any(item.kind not in KINDS for item in self.counts) or len({item.kind for item in self.counts})!=len(self.counts):raise ValueError('Invalid review summary')
        return self

def collect(session:Session,now:datetime|None=None):
    now=now or datetime.now(timezone.utc);stamp=timestamp(now.isoformat());counts=[]
    session.execute(text('BEGIN'))
    for kind,table,expiry in TABLES:
        clause=" AND expires_at > :expiry" if expiry else ''
        expiry_value=stamp if expiry=='text' else now.timestamp()
        count=session.execute(text(f"SELECT count(*) FROM {table} WHERE status='pending'{clause}"),{'expiry':expiry_value}).scalar_one()
        if count:counts.append(Count(kind=kind,count=count))
    session.rollback()
    return Summary(observed_at=stamp,coverage='database_only',counts=counts)

@router.get('/agent-review-summary',response_model=Summary)
def get_summary(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return collect(session)

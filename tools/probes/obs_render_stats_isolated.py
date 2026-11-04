"""Read rendering metrics from an isolated synthetic OBS; never alter its output."""
import sys
import obs_runtime_isolation as isolation

isolation.NEWSRS_EXPERIMENT = r'''
import asyncio,json,sys
sys.path[:0]=['/work/backend','/work/packages']
from newsrs.obs_status import get_snapshot
config=json.loads(sys.stdin.readline())
async def main():
 snapshot=await get_snapshot(config['port'],config['password'])
 stats=snapshot['render_stats']
 assert snapshot['active'] is False and isinstance(stats,dict)
 assert 0 <= stats['active_fps'] <= 1000 and 0 <= stats['average_render_ms'] <= 60000
 for key in ('render_skipped_frames','render_total_frames','output_skipped_frames','output_total_frames'):
  assert type(stats[key]) is int and stats[key]>=0
 print(json.dumps({'ok':True,'real_obs':True,'obs_version':snapshot['obs_version'],
  'websocket_version':snapshot['websocket_version'],'stream_active':snapshot['active'],
  'render_stats':stats,'no_user_profile':True,'no_actual_audio_device':True}))
asyncio.run(main())
'''
sys.argv=[sys.argv[0],'--obs-integration-software']
raise SystemExit(isolation.main())

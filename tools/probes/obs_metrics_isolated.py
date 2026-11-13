"""Read and persist two observations from isolated, non-streaming OBS."""
import contextlib, io, json, subprocess, sys
from pathlib import Path
import obs_runtime_isolation as isolation

control=subprocess.run([sys.executable,str(Path(__file__).with_name('obs_runtime_isolation.py')),'--negative-control'],capture_output=True,text=True,timeout=30,check=True)
if json.loads(control.stdout).get('negative_control_pass') is not True:
 raise SystemExit('Isolation negative control failed; OBS was not launched.')
isolation.NEWSRS_EXPERIMENT = r'''
import asyncio,json,sys,tempfile,time
from datetime import datetime,timezone
from pathlib import Path
sys.path[:0]=['/work/backend','/work/packages']
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.obs_status import get_snapshot
from newsrs.obs_metrics import Sampler,record,aggregate
from newsrs.migrate import upgrade_database
from newsrs.db import create_sqlite_engine
config=json.loads(sys.stdin.readline())
async def main():
 with tempfile.TemporaryDirectory(prefix='newsrs-test-observations-') as directory:
  path=Path(directory)/'newsrs.sqlite3';upgrade_database(path);engine=create_sqlite_engine(path)
  try:
   with Session(engine) as session:
    session.execute(text("INSERT INTO obs_alert_monitor(id,enabled,revision,state) VALUES(1,1,1,'starting')"));session.commit()
    sampler=Sampler()
    for index in range(2):
     snapshot=await get_snapshot(config['port'],config['password'])
     assert snapshot['active'] is False and snapshot['render_stats'] is not None
     now=datetime.now(timezone.utc);sample=sampler.sample(snapshot,None,now,time.monotonic())
     assert sample['state']=='inactive' and sample['fps'] is not None and sample['bitrate_kbps'] is None
     assert record(session,1,sample,now)
     if index==0:await asyncio.sleep(2)
    rows=[dict(row) for row in session.execute(text('SELECT * FROM obs_metric_samples ORDER BY observed_at,id')).mappings()]
    aggregated=aggregate(rows,60)
    assert len(rows)==2 and all(row['state']=='inactive' and row['fps'] is not None and row['bitrate_kbps'] is None for row in rows)
    assert len(aggregated)>=1 and all(row['state']=='inactive' and row['bitrate_kbps'] is None for row in aggregated)
    print(json.dumps({'ok':True,'real_obs':True,'obs_version':snapshot['obs_version'],'stream_active':snapshot['active'],'recorded_samples':len(rows),'fps_available':True,'bitrate_known':False,'aggregate_count':len(aggregated),'isolated_database':True,'no_user_profile':True}))
  finally:engine.dispose()
asyncio.run(main())
'''
sys.argv=[sys.argv[0],'--obs-integration-software']
output=io.StringIO()
with contextlib.redirect_stdout(output):
 code=isolation.main()
raw=output.getvalue();print(raw,end='')
try:
 result=json.loads(raw);smoke=result['obs_smoke'];test=smoke['integration']
 valid=(code==0 and result['pass'] is True and smoke['integration_exit_code']==0 and smoke['obs_exit_code']==0
        and test['ok'] is True and test['real_obs'] is True and test['stream_active'] is False and test['recorded_samples'] == 2 and test['bitrate_known'] is False)
except (KeyError,TypeError,ValueError):valid=False
if not valid:raise SystemExit('Isolated OBS observation was not fully verified.')


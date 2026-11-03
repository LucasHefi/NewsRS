#!/usr/bin/env python3
"""Opt-in isolated VST3 discovery tests with verified synthetic fixtures."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import time

from fastapi.testclient import TestClient
from newsrs.main import app
from newsrs.vst3_process import Vst3Error, scan_vst3_classes, scan_vst3_parameters


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-scan',action='store_true')
    parser.add_argument('--test-parameters',action='store_true')
    parser.add_argument('--host',type=Path,required=True)
    parser.add_argument('--host-sha256',required=True)
    parser.add_argument('--plugin',type=Path,required=True)
    parser.add_argument('--plugin-sha256',required=True)
    args=parser.parse_args()
    if not args.run_synthetic_scan:parser.error('Explicit --run-synthetic-scan is required.')
    host=args.host.resolve(strict=True);plugin=args.plugin.resolve(strict=True)
    binary=plugin/'Contents/x86_64-linux'/f'{plugin.stem}.so'
    if digest(host)!=args.host_sha256 or digest(binary)!=args.plugin_sha256:parser.error('Fixture hashes differ.')
    # Do not enter the app lifespan: this probe must not start schedulers or
    # access the user's database.
    client=TestClient(app,client=('127.0.0.1',1))
    try:
        payload={'host_path':str(host),'plugin_path':str(plugin),'confirmed':True}
        if client.post('/api/v1/vst3/scan',json={**payload,'confirmed':False}).status_code!=422:
            raise RuntimeError('Confirmation was not required.')
        if client.post('/api/v1/vst3/scan',json=payload,headers={'Origin':'https://evil.invalid'}).status_code!=403:
            raise RuntimeError('Foreign origin was not refused.')
        response=client.post('/api/v1/vst3/scan',json=payload)
        if response.status_code!=200:raise RuntimeError('The isolated API scan failed.')
        data=response.json(); classes=data['classes']
        wanted=[row for row in classes if row['class_id']=='647370206B31732020202020756E7363']
        if len(classes)!=194 or len(wanted)!=1 or wanted[0]['name']!='Compressor Stereo':
            raise RuntimeError('The real plugin classes did not match.')
        if str(host) in response.text or str(plugin) in response.text or data['compatibility_verified'] is not False:
            raise RuntimeError('The response disclosed paths or overstated compatibility.')
    finally:
        client.close()
    magic=b'NRSV3L\x01\x00'
    item=b'0'*32 + struct.pack('<I',4)+b'Test'+struct.pack('<I',0)+struct.pack('<I',0)
    cases={'oversized_count':magic+struct.pack('<I',513),
           'duplicate_id':magic+struct.pack('<I',2)+item+item,
           'oversized_name':magic+struct.pack('<I',1)+b'0'*32+struct.pack('<I',1025),
           'invalid_utf8':magic+struct.pack('<I',1)+b'0'*32+struct.pack('<I',1)+b'\xff',
           'truncated':magic+struct.pack('<I',1)+b'0'*5,
           'trailing_data':magic+struct.pack('<I',0)+b'unexpected'}
    rejected=[]
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-scan-test-') as directory:
        root=Path(directory)
        for name,reply in cases.items():
            fake=root/('host-'+name)
            fake.write_text('#!/usr/bin/python3\nimport os\nos.write(1,'+repr(reply)+')\n')
            fake.chmod(0o700)
            try:scan_vst3_classes(fake,plugin,timeout=4)
            except Vst3Error:rejected.append(name)
            else:raise RuntimeError('Malformed response was accepted: '+name)
        fake=root/'host-stall'
        fake.write_text('#!/usr/bin/python3\nimport os,time\nos.write(1,'+repr(magic)+')\ntime.sleep(30)\n')
        fake.chmod(0o700)
        started=time.monotonic()
        try:scan_vst3_classes(fake,plugin,timeout=.5)
        except Vst3Error:pass
        else:raise RuntimeError('Stalled scan was accepted.')
        if time.monotonic()-started>10:raise RuntimeError('Stalled scan did not stop in time.')
    parameter_result=None
    if args.test_parameters:
        class_id='647370206B31732020202020756E7363'
        values=scan_vst3_parameters(host,plugin,class_id)
        gain=[item for item in values if item['id']==536350147 and item['editable']]
        if len(gain)!=1:raise RuntimeError('Expected gain parameter is unavailable.')
        pmagic=b'NRSV3P\x01\x00'
        row=struct.pack('<Iiidd',42,0,1,.5,.5)+struct.pack('<I',4)+b'Gain'+struct.pack('<I',0)
        malformed={'too_many':pmagic+struct.pack('<I',1025), 'duplicate_id':pmagic+struct.pack('<I',2)+row+row,
                   'nan':pmagic+struct.pack('<I',1)+struct.pack('<Iiidd',42,0,1,float('nan'),.5),
                   'too_long':pmagic+struct.pack('<I',1)+struct.pack('<Iiidd',42,0,1,.5,.5)+struct.pack('<I',1025),
                   'invalid_utf8':pmagic+struct.pack('<I',1)+struct.pack('<Iiidd',42,0,1,.5,.5)+struct.pack('<I',1)+b'\xff',
                   'truncated':pmagic+struct.pack('<I',1)+b'\x00', 'trailing':pmagic+struct.pack('<I',0)+b'bad'}
        rejected_params=[]
        with tempfile.TemporaryDirectory(prefix='newsrs-vst3-param-scan-test-') as directory:
            root=Path(directory)
            for name,reply in malformed.items():
                fake=root/('host-'+name);fake.write_text('#!/usr/bin/python3\nimport os\nos.write(1,'+repr(reply)+')\n');fake.chmod(0o700)
                try:scan_vst3_parameters(fake,plugin,class_id,timeout=4)
                except Vst3Error:rejected_params.append(name)
                else:raise RuntimeError('Malformed parameter response accepted: '+name)
            fake=root/'host-stall';fake.write_text('#!/usr/bin/python3\nimport os,time\nos.write(1,'+repr(pmagic)+')\ntime.sleep(30)\n');fake.chmod(0o700)
            started=time.monotonic()
            try:scan_vst3_parameters(fake,plugin,class_id,timeout=.5)
            except Vst3Error:pass
            else:raise RuntimeError('Stalled parameter scan was accepted.')
            if time.monotonic()-started>10:raise RuntimeError('Stalled parameter scan did not stop in time.')
        parameter_result={'count':len(values),'gain_identified':True,'rejected_malformed_responses':rejected_params,'stalled_scan_rejected':True}
    print(json.dumps({'ok':True,'real_class_count':len(classes),'compressor_found_once':True,
        'confirmation_and_origin_enforced':True,'paths_not_returned':True,'compatibility_not_claimed':True,
        'rejected_malformed_responses':rejected,'stalled_scan_rejected':True,
        'host_sha256':args.host_sha256,'plugin_binary_sha256':args.plugin_sha256,
        'parameter_test':parameter_result,'system_configuration_changed':False},indent=2))


if __name__=='__main__':main()

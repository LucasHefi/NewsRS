"""Exercise the pinned DISTRHO 3 Band EQ VST3 in a disposable Windows runner.

This executes third-party native code: use only on a disposable test machine.
The caller must verify the downloaded archive and extracted plugin hashes.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile

from check import invoke


def parameters(data):
    if data[:8] != b'NRSV3P\x01\x00':
        raise ValueError('Unexpected parameter list header')
    count, = struct.unpack_from('<I', data, 8)
    if count > 1024:
        raise ValueError('Too many effect parameters')
    position = 12
    found = []
    identifiers = set()
    for _ in range(count):
        identifier, steps, flags, default, current = struct.unpack_from('<Iiidd', data, position)
        position += 28
        if (identifier in identifiers or not 0 <= steps <= 1000000 or flags < 0
                or not math.isfinite(default) or not 0 <= default <= 1
                or not math.isfinite(current) or not 0 <= current <= 1):
            raise ValueError('Invalid parameter metadata')
        identifiers.add(identifier)
        fields = []
        for _ in range(2):
            size, = struct.unpack_from('<I', data, position)
            position += 4
            if size > 1024 or position + size > len(data):
                raise ValueError('Invalid parameter text')
            value = data[position:position + size].decode('utf-8')
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                raise ValueError('Invalid parameter text')
            fields.append(value)
            position += size
        if not fields[0]:
            raise ValueError('Missing parameter name')
        found.append({'id': identifier, 'steps': steps, 'flags': flags,
                      'default': default, 'current': current, 'title': fields[0], 'unit': fields[1]})
    if position != len(data):
        raise ValueError('Unexpected trailing parameter data')
    return found


def configured_output(host, plugin, identifier, audio_payload, frames, changes, *, realtime=False):
    configuration = struct.pack('<I', len(changes))
    configuration += b''.join(struct.pack('<Id', parameter, value) for parameter, value in changes)
    result = invoke(host, plugin, ('--realtime-configured=' if realtime else '--configured=') + identifier,
                    configuration + audio_payload)
    if result.returncode:
        raise RuntimeError(f'Configured processing failed ({result.returncode}): {result.stderr.decode(errors="replace")}')
    if result.stdout[:8] != (b'NRSV3\x05\x00\x00' if realtime else b'NRSV3\x03\x00\x00'):
        raise ValueError('Unexpected configured processing header')
    latency, accepted = struct.unpack_from('<II', result.stdout, 8)
    if accepted != len(changes):
        raise ValueError('Parameter acknowledgement mismatch')
    position = 16
    output = []
    for _ in range(frames // 512):
        if struct.unpack_from('<I', result.stdout, position)[0] != 512:
            raise ValueError('Unexpected configured block length')
        position += 4
        output.extend(struct.unpack_from('<1024f', result.stdout, position))
        position += 4096
    if position != len(result.stdout) or not all(math.isfinite(value) and abs(value) < 4 for value in output):
        raise ValueError('Invalid configured stereo output')
    return output, latency


def main():
    if sys.platform != 'win32' or len(sys.argv) != 3:
        raise SystemExit('Run only on Windows with the freshly built host and verified test effect.')
    host, plugin = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))
    from newsrs.windows_vst3_scan import scan_classes, scan_parameters
    from newsrs.windows_vst3_bundle import inventory_bundle
    from newsrs.windows_yue_inputs import ExpectedInput
    binary = plugin/'Contents'/'x86_64-win'/(plugin.stem+'.vst3')
    def expected(path):
        with path.open('rb') as stream: digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        return ExpectedInput(path, path.stat().st_size, digest)
    scanned = scan_classes(expected(host), expected(binary), plugin_bundle=plugin)
    if not any(item['name'] == '3 Band EQ' and item['vendor'] == 'DISTRHO' for item in scanned):
        raise RuntimeError('Bounded Windows class scan missed DISTRHO EQ')
    resource_dir = plugin/'Contents'/'Resources'; resource_dir.mkdir()
    resource = resource_dir/'synthetic-resource.txt'; resource.write_text('sample', encoding='utf-8')
    from newsrs.windows_files import create_private_directory, hold_directory
    with tempfile.TemporaryDirectory(prefix='newsrs-vst-stage-', dir=os.environ['RUNNER_TEMP']) as temporary:
        parent = Path(temporary); staged_root = parent/'stage'; rejected_root = parent/'rejected'
        with hold_directory(parent):
            create_private_directory(staged_root); create_private_directory(rejected_root)
        import newsrs.windows_vst3_bundle as bundle_inventory
        from types import SimpleNamespace
        from newsrs.vst3_process import Vst3Error
        original_disk_usage = bundle_inventory.shutil.disk_usage
        try:
            with inventory_bundle(host, plugin) as source:
                bundle_inventory.shutil.disk_usage = lambda _: SimpleNamespace(free=0)
                try: source['stage_to'](rejected_root)
                except Vst3Error: pass
                else: raise RuntimeError('Insufficient disk space was accepted')
                def unavailable(_): raise OSError('simulated disk error')
                bundle_inventory.shutil.disk_usage = unavailable
                try: source['stage_to'](rejected_root)
                except Vst3Error: pass
                else: raise RuntimeError('Unknown disk space was accepted')
                if any(rejected_root.iterdir()): raise RuntimeError('Disk preflight created staged files')
        finally:
            bundle_inventory.shutil.disk_usage = original_disk_usage
        with inventory_bundle(host, plugin) as source:
            added = plugin/'synthetic-stage-change.txt'; added.write_text('changed', encoding='utf-8')
            try:
                from newsrs.vst3_process import Vst3Error
                try: source['stage_to'](rejected_root)
                except Vst3Error: pass
                else: raise RuntimeError('Changed source was staged')
                if any(rejected_root.iterdir()): raise RuntimeError('Changed source left staged files')
            finally: added.unlink()
        with inventory_bundle(host, plugin) as source:
            source['manifest']['files'][1]['path'] = '../../not-a-target'
            staged = source['stage_to'](staged_root)
            if staged['signature'] != source['signature']:
                raise RuntimeError('Staged signature differs from source')
            if (staged['bundle']/'Contents'/'Resources'/'synthetic-resource.txt').read_text() != 'sample':
                raise RuntimeError('Staged bundle resource differs')
            with inventory_bundle(staged['host'], staged['bundle']) as copied:
                if scan_classes(copied['host'], copied['plugin'], plugin_bundle=copied['bundle']) != scanned:
                    raise RuntimeError('Staged effect did not scan')
            try: source['stage_to'](staged_root)
            except Vst3Error: pass
            else: raise RuntimeError('Nonempty stage was accepted')
    print(json.dumps({'windows_private_bundle_stage_verified':True, 'source_changes_rejected':True,
                      'disk_preflight_rejected_without_writes':True}), flush=True)
    with inventory_bundle(host, plugin) as inventory:
        if not any(item['path'] == 'Contents/Resources/synthetic-resource.txt' for item in inventory['manifest']['files']):
            raise RuntimeError('Bundle resource was missing from inventory')
        if scan_classes(inventory['host'], inventory['plugin'], plugin_bundle=inventory['bundle']) != scanned:
            raise RuntimeError('Guarded bundle scan differs')
        inventory['verify_unchanged']()
        try:
            with binary.open('ab') as stream: stream.write(b'changed')
        except OSError: pass
        else: raise RuntimeError('Guarded plugin binary accepted concurrent write')
        extra = plugin/'synthetic-added-resource.txt'
        extra.write_text('synthetic', encoding='utf-8')
        try:
            from newsrs.vst3_process import Vst3Error
            try: inventory['verify_unchanged']()
            except Vst3Error: pass
            else: raise RuntimeError('Added bundle resource was not detected')
        finally:
            extra.unlink()
    with inventory_bundle(host, plugin) as first:
        signature = first['signature']
    with inventory_bundle(host, plugin) as second:
        if second['signature'] != signature: raise RuntimeError('Unchanged bundle identity was unstable')
    import newsrs.windows_vst3_bundle as bundle_inventory
    previous_limit = bundle_inventory.MAX_ENTRIES
    try:
        bundle_inventory.MAX_ENTRIES = 3
        try:
            with inventory_bundle(host, plugin): pass
        except Vst3Error: pass
        else: raise RuntimeError('Oversized bundle inventory was accepted')
    finally:
        bundle_inventory.MAX_ENTRIES = previous_limit
    hardlink = plugin/'synthetic-hardlink.bin'
    os.link(binary, hardlink)
    try:
        try:
            with inventory_bundle(host, plugin): pass
        except Vst3Error: pass
        else: raise RuntimeError('Hard-linked plugin file was accepted')
    finally:
        hardlink.unlink()
    resource.unlink(); resource_dir.rmdir()
    print(json.dumps({'windows_guarded_bundle_inventory':True, 'added_resource_detected':True}), flush=True)
    print(json.dumps({'windows_bounded_real_class_scan':True}), flush=True)
    listing = invoke(host, plugin, '--list')
    if listing.returncode:
        raise RuntimeError(f'Plugin listing failed ({listing.returncode}): {listing.stderr.decode(errors="replace")}')
    data = listing.stdout
    if data[:8] != b'NRSV3L\x01\x00' or struct.unpack_from('<I', data, 8)[0] != 1:
        raise ValueError('Expected exactly one VST3 audio class')
    identifier = data[12:44].decode('ascii')
    position = 44
    strings = []
    for _ in range(3):
        size, = struct.unpack_from('<I', data, position)
        position += 4
        if size > 1024 or position + size > len(data):
            raise ValueError('Invalid class metadata')
        strings.append(data[position:position + size].decode('utf-8'))
        position += size
    if position != len(data) or strings[:2] != ['3 Band EQ', 'DISTRHO']:
        raise ValueError('Unexpected effect identity')
    frames = 4096
    samples = [0.2 * math.sin(2 * math.pi * (440 if channel == 0 else 660) * frame / 48000)
               for frame in range(frames) for channel in range(2)]
    payload = b''.join(struct.pack('<I', 512) + struct.pack('<1024f', *samples[i:i + 1024])
                       for i in range(0, len(samples), 1024)) + struct.pack('<I', 0)
    rendered = invoke(host, plugin, identifier, payload)
    if rendered.returncode:
        raise RuntimeError(f'Plugin processing failed ({rendered.returncode}): {rendered.stderr.decode(errors="replace")}')
    if rendered.stdout[:8] != b'NRSV3\x02\x00\x00':
        raise ValueError('Unexpected processing header')
    latency, = struct.unpack_from('<I', rendered.stdout, 8)
    position = 12
    output = []
    for _ in range(frames // 512):
        if struct.unpack_from('<I', rendered.stdout, position)[0] != 512:
            raise ValueError('Unexpected block length')
        position += 4
        output.extend(struct.unpack_from('<1024f', rendered.stdout, position))
        position += 4096
    if position != len(rendered.stdout) or not all(math.isfinite(value) and abs(value) < 4 for value in output):
        raise ValueError('Invalid stereo output')
    rms = [math.sqrt(sum(value * value for value in output[channel::2]) / frames) for channel in range(2)]
    if not all(value > 0.001 for value in rms):
        raise ValueError('Stereo output is silent')
    metadata_result = invoke(host, plugin, '--parameters=' + identifier)
    if metadata_result.returncode:
        raise RuntimeError(f'Parameter scan failed ({metadata_result.returncode}): {metadata_result.stderr.decode(errors="replace")}')
    metadata = parameters(metadata_result.stdout)
    scanned_parameters = scan_parameters(expected(host), expected(binary), identifier, plugin_bundle=plugin)
    if [{k:v for k,v in item.items() if k != 'editable'} for item in scanned_parameters] != metadata:
        raise RuntimeError('Bounded Windows parameter scan differs from the direct host')
    print(json.dumps({'windows_bounded_real_parameter_scan':True, 'parameter_count':len(scanned_parameters)}), flush=True)
    candidates = [p for p in metadata if p['steps'] == 0 and p['flags'] & 1
                  and not p['flags'] & (2 | 16 | 32768)]
    candidates.sort(key=lambda p: not any(word in p['title'].casefold() for word in ('gain', 'low', 'mid', 'high')))
    if not candidates:
        raise ValueError('No continuously adjustable automatable parameter')
    baseline, baseline_latency = configured_output(host, plugin, identifier, payload, frames, [])
    repeat, repeat_latency = configured_output(host, plugin, identifier, payload, frames, [])
    if repeat != baseline or repeat_latency != baseline_latency:
        raise ValueError('Repeated default processing is not deterministic')
    selected = None
    for parameter in candidates[:32]:
        value = 1.0 if parameter['current'] < 0.5 else 0.0
        adjusted, adjusted_latency = configured_output(host, plugin, identifier, payload, frames,
                                                        [(parameter['id'], value)])
        difference = [math.sqrt(sum((a - b) ** 2 for a, b in zip(baseline[channel::2], adjusted[channel::2])) / frames)
                      for channel in range(2)]
        if max(difference) > 0.001:
            selected = {'id': parameter['id'], 'title': parameter['title'], 'value': value,
                        'previous_value': parameter['current'], 'difference_rms': difference,
                        'adjusted_latency_samples': adjusted_latency}
            break
    if selected is None:
        raise ValueError('No tested parameter measurably changed the synthetic audio')
    realtime_base, realtime_latency = configured_output(host, plugin, identifier, payload, frames, [], realtime=True)
    realtime_changed, realtime_changed_latency = configured_output(host, plugin, identifier, payload, frames,
        [(selected['id'], selected['value'])], realtime=True)
    realtime_difference = [math.sqrt(sum((a-b) ** 2 for a,b in zip(realtime_base[channel::2], realtime_changed[channel::2])) / frames)
                           for channel in range(2)]
    if max(realtime_difference) <= .001:
        raise ValueError('Configured realtime processing did not change synthetic audio')
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise RuntimeError('Internal adapter check requires a disposable GitHub-hosted runner')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    binary = plugin / 'Contents' / 'x86_64-win' / (plugin.stem + '.vst3')
    if not host.is_relative_to(runner) or not plugin.is_relative_to(runner) or not binary.is_file():
        raise RuntimeError('Internal adapter requires the freshly built host and pinned test effect')
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))
    from newsrs.windows_vst3_process import WindowsVst3Process
    from newsrs.windows_yue_inputs import ExpectedInput
    def expected(path):
        with path.open('rb') as stream: digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        return ExpectedInput(path, path.stat().st_size, digest)
    output_adapter = []
    with WindowsVst3Process(expected(host), expected(binary), identifier, plugin_bundle=plugin,
                            parameters=[{'id':selected['id'], 'value':selected['value']}], block_timeout=1) as effect:
        if effect.latency_frames != realtime_changed_latency: raise ValueError('Adapter latency differs')
        for index in range(0, len(samples), 1024):
            block = struct.pack('<1024f', *samples[index:index+1024])
            output_adapter.extend(value[0] for value in struct.iter_unpack('<f', effect.process_block(block)))
    if len(output_adapter) != len(realtime_changed) or any(abs(a-b) > 1e-6 for a,b in zip(output_adapter, realtime_changed)):
        raise ValueError('Adapter output differs from direct realtime host output')
    unavailable = next(value for value in range(0xffffffff, 0, -1)
                       if value not in {parameter['id'] for parameter in metadata})
    invalid = invoke(host, plugin, '--configured=' + identifier,
                     struct.pack('<IId', 1, unavailable, 0.5) + payload)
    if invalid.returncode != 29:
        raise ValueError('Unknown parameter was not rejected')
    print(json.dumps({'ok': True, 'name': strings[0], 'vendor': strings[1], 'version': strings[2],
                      'class_id': identifier, 'frames': frames, 'channels': 2,
                      'latency_samples': latency, 'output_rms': rms,
                      'finite_bounded_output': True, 'parameter_count': len(metadata),
                      'configured_baseline_latency_samples': baseline_latency,
                      'repeated_default_matches': True, 'adjusted_parameter': selected,
                      'realtime_configured_output_finite': True, 'realtime_parameter_difference_rms': realtime_difference,
                      'realtime_latency_samples': realtime_latency, 'realtime_changed_latency_samples': realtime_changed_latency,
                      'unknown_parameter_rejected': True, 'internal_adapter_matches_direct_host': True}))


if __name__ == '__main__':
    main()

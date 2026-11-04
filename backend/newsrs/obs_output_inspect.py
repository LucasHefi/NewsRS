"""Read selected, non-secret output-profile fields from a local OBS.

These are configuration values, not a claim about the active encoder or the
bitrate reaching viewers. The client cannot choose arbitrary OBS parameters.
"""
import asyncio
from datetime import datetime, timezone
import re
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from newsrs.obs_status import CheckInput, MAX_MESSAGE, MESSAGES, ObsProblem, _dictionary, _log, _receive, _send, _string, _token
from newsrs.obs_video_apply import _local

router = APIRouter(prefix='/api/v1/obs/output', tags=['obs'])
_COMMON = (('Output', 'Mode'), ('Audio', 'SampleRate'), ('Audio', 'ChannelSetup'), ('Stream1', 'EnableMultitrackVideo'))
_SIMPLE = (('SimpleOutput', 'VBitrate'), ('SimpleOutput', 'ABitrate'), ('SimpleOutput', 'StreamEncoder'), ('SimpleOutput', 'StreamAudioEncoder'))
_ADVANCED = (('AdvOut', 'Encoder'), ('AdvOut', 'AudioEncoder'), ('AdvOut', 'TrackIndex'))
_TRACKS = tuple(('AdvOut', f'Track{index}Bitrate') for index in range(1, 7))
_ALLOWED = frozenset((*_COMMON, *_SIMPLE, *_ADVANCED, *_TRACKS))
_SIMPLE_ENCODERS = {
    'x264': ('x264', 'h264'), 'x264_lowcpu': ('x264', 'h264'),
    'nvenc': ('nvenc', 'h264'), 'nvenc_hevc': ('nvenc', 'hevc'), 'nvenc_av1': ('nvenc', 'av1'),
    'qsv': ('other', 'h264'), 'qsv_av1': ('other', 'av1'), 'amd': ('other', 'h264'),
    'amd_hevc': ('other', 'hevc'), 'amd_av1': ('other', 'av1'),
    'apple_h264': ('other', 'h264'), 'apple_hevc': ('other', 'hevc'),
}
_ADVANCED_ENCODERS = {
    'obs_x264': ('x264', 'h264'), 'ffmpeg_nvenc': ('nvenc', 'h264'),
    'obs_nvenc_h264_tex': ('nvenc', 'h264'), 'obs_nvenc_hevc_tex': ('nvenc', 'hevc'),
    'obs_nvenc_av1_tex': ('nvenc', 'av1'),
}
_AUDIO_ENCODERS = {'aac': 'aac', 'opus': 'opus', 'ffmpeg_aac': 'aac', 'libfdk_aac': 'aac', 'CoreAudio_AAC': 'aac', 'ffmpeg_opus': 'opus'}


async def _call(ws, name, parameter=None):
    if name not in ('GetVersion', 'GetProfileList', 'GetProfileParameter'):
        raise ObsProblem('invalid_response')
    request = {'requestType': name, 'requestId': str(uuid4())}
    if parameter is not None:
        if name != 'GetProfileParameter' or parameter not in _ALLOWED:
            raise ObsProblem('invalid_response')
        request['requestData'] = {'parameterCategory': parameter[0], 'parameterName': parameter[1]}
    await _send(ws, {'op': 6, 'd': request})
    message = await _receive(ws); body = _dictionary(message.get('d'))
    if message.get('op') != 7 or body.get('requestId') != request['requestId'] or body.get('requestType') != name:
        raise ObsProblem('invalid_response')
    status = _dictionary(body.get('requestStatus'))
    if type(status.get('result')) is not bool:
        raise ObsProblem('invalid_response')
    if not status['result']:
        raise ObsProblem('request_failed')
    return _dictionary(body.get('responseData', {}))


async def _value(ws, key):
    data = await _call(ws, 'GetProfileParameter', key)
    value = data.get('parameterValue')
    # Never reflect unknown strings; a malformed server may return credentials.
    return value if isinstance(value, str) and len(value) <= 128 else None


def _number(value, low, high):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,7}', value, flags=re.ASCII):
        return None
    number = int(value)
    return number if low <= number <= high else None


def _boolean(value):
    if value in ('true', '1'): return True
    if value in ('false', '0'): return False
    return None


async def _snapshot(ws):
    common = {key: await _value(ws, key) for key in _COMMON}
    mode = common[('Output', 'Mode')]
    fields = _SIMPLE if mode == 'Simple' else (*_ADVANCED, *_TRACKS) if mode == 'Advanced' else ()
    return common | {key: await _value(ws, key) for key in fields}


def _summary(values, version):
    mode_raw = values.get(('Output', 'Mode'))
    mode = {'Simple': 'simple', 'Advanced': 'advanced'}.get(mode_raw, 'unknown')
    encoder, codec = (None, None)
    video_kbps = audio_kbps = audio_track = None
    audio_codec = None
    if mode == 'simple':
        encoder, codec = _SIMPLE_ENCODERS.get(values.get(('SimpleOutput', 'StreamEncoder')), (None, None))
        video_kbps = _number(values.get(('SimpleOutput', 'VBitrate')), 1, 1_000_000)
        audio_kbps = _number(values.get(('SimpleOutput', 'ABitrate')), 1, 10_000)
        audio_codec = _AUDIO_ENCODERS.get(values.get(('SimpleOutput', 'StreamAudioEncoder')))
    elif mode == 'advanced':
        encoder, codec = _ADVANCED_ENCODERS.get(values.get(('AdvOut', 'Encoder')), (None, None))
        audio_codec = _AUDIO_ENCODERS.get(values.get(('AdvOut', 'AudioEncoder')))
        audio_track = _number(values.get(('AdvOut', 'TrackIndex')), 1, 6)
        if audio_track is not None:
            audio_kbps = _number(values.get(('AdvOut', f'Track{audio_track}Bitrate')), 1, 10_000)
    return {'supported': True, 'mode': mode, 'obs_version': version,
            'encoder': encoder, 'video_codec': codec, 'video_kbps': video_kbps,
            'audio_codec': audio_codec, 'audio_kbps': audio_kbps, 'audio_track': audio_track,
            'audio_sample_rate': _number(values.get(('Audio', 'SampleRate')), 8000, 384000),
            'audio_channels': {'Mono': 1, 'Stereo': 2}.get(values.get(('Audio', 'ChannelSetup'))),
            'multitrack_video': _boolean(values.get(('Stream1', 'EnableMultitrackVideo'))),
            'observed_at': datetime.now(timezone.utc).isoformat()}


async def inspect(port: int, password: str):
    try:
        async with asyncio.timeout(20):
            async with connect(f'ws://127.0.0.1:{port}', proxy=None, compression=None, logger=_log,
                               max_size=MAX_MESSAGE, max_queue=4, open_timeout=3, close_timeout=1,
                               ping_interval=None) as ws:
                hello = await _receive(ws); info = _dictionary(hello.get('d'))
                if hello.get('op') != 0 or type(info.get('rpcVersion')) is not int or info['rpcVersion'] < 1:
                    raise ObsProblem('invalid_response')
                if info.get('authentication') is None:
                    raise ObsProblem('authentication_required')
                auth = _dictionary(info['authentication'])
                token = _token(password, _string(auth.get('salt'), 512), _string(auth.get('challenge'), 512))
                await _send(ws, {'op': 1, 'd': {'rpcVersion': 1, 'authentication': token, 'eventSubscriptions': 0}})
                try:
                    identified = await _receive(ws)
                except ConnectionClosed:
                    raise ObsProblem('authentication') from None
                if identified.get('op') != 2 or _dictionary(identified.get('d')).get('negotiatedRpcVersion') != 1:
                    raise ObsProblem('authentication')
                version = await _call(ws, 'GetVersion')
                requests = version.get('availableRequests')
                if not isinstance(requests, list) or len(requests) > 10000 or not all(isinstance(x, str) and len(x) <= 500 for x in requests):
                    raise ObsProblem('invalid_response')
                if 'GetProfileParameter' not in requests or 'GetProfileList' not in requests:
                    return {'supported': False}
                obs_version = version.get('obsVersion')
                obs_version = obs_version if isinstance(obs_version, str) and re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,3}){1,3}', obs_version, re.ASCII) else None
                profile_before = _string((await _call(ws, 'GetProfileList')).get('currentProfileName'), 500)
                first = await _snapshot(ws)
                second = await _snapshot(ws)
                profile_after = _string((await _call(ws, 'GetProfileList')).get('currentProfileName'), 500)
                if first != second or profile_before != profile_after:
                    raise ObsProblem('profile_changed')
                return _summary(second, obs_version)
    except ObsProblem:
        raise
    except (TimeoutError, OSError, ConnectionClosed) as error:
        raise ObsProblem('timeout' if isinstance(error, TimeoutError) else 'unavailable') from None
    except Exception:
        raise ObsProblem('invalid_response') from None


@router.post('/inspect')
async def inspect_output(data: CheckInput, request: Request, response: Response):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    try:
        return await inspect(data.port, data.password.get_secret_value())
    except ObsProblem as error:
        if error.code == 'profile_changed':
            raise HTTPException(409, 'Profil OBS se během čtení změnil. Načtěte jej znovu.', headers={'Cache-Control':'no-store'}) from None
        raise HTTPException(409 if error.code == 'authentication_required' else 502,
                            MESSAGES.get(error.code, MESSAGES['invalid_response']), headers={'Cache-Control':'no-store'}) from None

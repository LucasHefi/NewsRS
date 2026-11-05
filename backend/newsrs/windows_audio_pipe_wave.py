"""Validate an approved WAV received over an authenticated audio pipe.

The caller owns and authenticates the pipe and supplies the expected playlist
frame count. Temporary bytes are not playable until the complete response,
content hash and WAV metadata have all been checked.
"""
from contextlib import contextmanager
import hashlib
import re
import tempfile
import wave

from newsrs.windows_audio_pipe_api import MAX_AUDIO_BYTES, PipeRequestError


@contextmanager
def verified_wave(client, entry_id: str, audio_token: str, expected_frames: int):
    if type(expected_frames) is not int or not 1 <= expected_frames <= (MAX_AUDIO_BYTES - 44) // 4:
        raise PipeRequestError('Invalid expected audio duration')
    digest = hashlib.sha256()
    with tempfile.TemporaryFile(mode='w+b') as temporary:
        def consume(chunk):
            if temporary.write(chunk) != len(chunk):
                raise OSError('Incomplete temporary audio write')
            digest.update(chunk)
        response = client.request({'operation':'audio', 'entry_id':entry_id,
                                   'headers':{'authorization':'Bearer ' + audio_token}}, consume)
        etag = response.headers.get('etag', '')
        media = response.headers.get('content-type', '').split(';', 1)[0].lower()
        if (response.status != 200 or media != 'audio/wav' or not re.fullmatch(r'"[0-9a-f]{64}"', etag)
                or digest.hexdigest() != etag[1:-1]):
            raise PipeRequestError('Audio response failed verification')
        temporary.seek(0)
        try:
            with wave.open(temporary, 'rb') as audio:
                if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getnframes(), audio.getcomptype()) != (2, 2, 48000, expected_frames, 'NONE'):
                    raise PipeRequestError('Audio format or length differs from playlist')
                count = 0
                while data := audio.readframes(16384):
                    if len(data) % 4: raise PipeRequestError('Incomplete stereo frame')
                    count += len(data) // 4
                if count != expected_frames:
                    raise PipeRequestError('Incomplete audio data')
                audio.rewind()
                yield audio
        except (wave.Error, EOFError):
            raise PipeRequestError('Invalid WAV data') from None

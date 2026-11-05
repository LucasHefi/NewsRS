import hashlib
import io
from types import SimpleNamespace
import wave

import pytest

from newsrs.windows_audio_pipe_api import PipeRequestError
from newsrs.windows_audio_pipe_wave import verified_wave


def sample():
    file = io.BytesIO()
    with wave.open(file, 'wb') as output:
        output.setnchannels(2); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(b'\x01\x00\x02\x00' * 40)
    return file.getvalue()


class Client:
    def __init__(self, data, etag=None, status=200):
        self.data, self.etag, self.status = data, etag or '"' + hashlib.sha256(data).hexdigest() + '"', status
    def request(self, message, consume):
        assert message['operation'] == 'audio'
        for index in range(0, len(self.data), 17): consume(self.data[index:index + 17])
        return SimpleNamespace(status=self.status, headers={'content-type':'audio/wav', 'etag':self.etag})


def test_fully_checked_audio_can_be_read_and_is_cleaned_up():
    with verified_wave(Client(sample()), 'entry', 'token', 40) as audio:
        assert audio.getnframes() == 40 and audio.readframes(40) == b'\x01\x00\x02\x00' * 40
    assert audio._file is None


def test_invalid_hash_length_and_truncated_wave_are_never_exposed():
    for client, frames in [(Client(sample(), etag='"' + '0' * 64 + '"'), 40),
                           (Client(sample()), 41), (Client(sample()[:-4]), 40), (Client(sample(), status=409), 40)]:
        with pytest.raises(PipeRequestError):
            with verified_wave(client, 'entry', 'token', frames): pytest.fail('Unverified data escaped')

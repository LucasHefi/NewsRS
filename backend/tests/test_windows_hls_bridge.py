from copy import deepcopy

import pytest

from newsrs.windows_hls_bridge import validate_config


def test_child_configuration_requires_private_pipe_distinct_scopes_and_existing_encoder(tmp_path):
    ffmpeg = tmp_path / 'ffmpeg.exe'
    ffmpeg.touch()
    config = {'pipe': r'\\.\pipe\newsrs-audio-' + 'a' * 32, 'server_handle': 1,
              'audio': 'a' * 43, 'playlist': 'p' * 43, 'playback': 'b' * 43,
              'ffmpeg': str(ffmpeg)}
    assert validate_config(config) == ffmpeg
    for changes in ({'pipe': r'\\.\pipe\other'}, {'server_handle': True}, {'server_handle': 0},
                    {'audio': 'bad'}, {'audio': 'p' * 43}, {'ffmpeg': 'relative.exe'},
                    {'ffmpeg': str(tmp_path / 'missing.exe')}, {'extra': 'unexpected'}):
        invalid = deepcopy(config)
        invalid.update(changes)
        with pytest.raises(ValueError): validate_config(invalid)

from copy import deepcopy

import pytest

from newsrs.windows_hls_bridge import build_internal_effect, validate_config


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


def test_internal_effect_requires_pinned_files_and_valid_parameters(tmp_path):
    config = {'host':str(tmp_path/'host.exe'), 'plugin':str(tmp_path/'effect.vst3'),
              'host_size':1, 'plugin_size':2, 'host_sha256':'a'*64, 'plugin_sha256':'b'*64,
              'class_id':'1'*32, 'bundle':None, 'parameters':[], 'on_failure':'stop'}
    assert build_internal_effect(config).active is False
    for changes in ({'host':'relative'}, {'plugin_size':True}, {'host_sha256':'x'*64},
                    {'class_id':'bad'}, {'on_failure':'ignore'}, {'parameters':[{'id':1,'value':float('nan')}]},
                    {'extra':'unexpected'}):
        invalid = {**config, **changes}
        with pytest.raises(ValueError): build_internal_effect(invalid)

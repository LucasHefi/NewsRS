import shutil
import subprocess
from pathlib import Path

import pytest

from newsrs.ssh_tunnel import TunnelConfig, TunnelError, _command, _validated


@pytest.fixture
def config(tmp_path):
    identity = tmp_path / 'identity'
    known = tmp_path / 'known_hosts'
    identity.write_text('synthetic key; never used to authenticate')
    known.write_text('synthetic host key')
    return TunnelConfig(host='music.example.org', user='editor', identity=identity, known_hosts=known)


def test_ssh_configuration_uses_only_explicit_pinned_loopback_forward(config, tmp_path):
    ssh = shutil.which('ssh')
    if ssh is None:
        pytest.skip('OpenSSH client is not installed')
    command = _command(config, ssh, str(tmp_path / 'control'))
    evaluated = subprocess.run([command[0], '-G', *command[1:]], capture_output=True, text=True, check=True).stdout
    lines = evaluated.splitlines()
    assert 'stricthostkeychecking true' in lines
    assert 'exitonforwardfailure yes' in lines
    assert 'forwardagent no' in lines and 'forwardx11 no' in lines
    assert 'identitiesonly yes' in lines
    assert 'passwordauthentication no' in lines and 'kbdinteractiveauthentication no' in lines
    assert 'userknownhostsfile ' + str(config.known_hosts) in lines
    assert 'globalknownhostsfile ' + __import__('os').devnull in lines
    assert 'localforward [127.0.0.1]:18765 [127.0.0.1]:18765' in lines
    assert not any(line.startswith(('remoteforward ', 'dynamicforward ', 'proxycommand ')) for line in lines)
    assert command[-2:] == ['--', 'music.example.org']


@pytest.mark.parametrize('host', ['-oProxyCommand=x', 'user@host', 'https://example.org', 'a;touch/tmp/x', 'x y', 'bad..example', ''])
def test_rejects_ambiguous_or_option_like_host(config, host):
    with pytest.raises(TunnelError):
        _validated(TunnelConfig(host=host, user=config.user, identity=config.identity, known_hosts=config.known_hosts))


@pytest.mark.parametrize('user', ['-o', 'user@host', 'a b', '../user', '', 'x\ny'])
def test_rejects_ambiguous_user(config, user):
    with pytest.raises(TunnelError):
        _validated(TunnelConfig(host=config.host, user=user, identity=config.identity, known_hosts=config.known_hosts))


def test_requires_existing_unambiguous_key_and_known_hosts(config, tmp_path):
    for bad in (tmp_path / 'missing', tmp_path / 'has space', tmp_path / 'percent%h'):
        if bad.name != 'missing': bad.write_text('synthetic')
        with pytest.raises(TunnelError):
            _validated(TunnelConfig(host=config.host, user=config.user, identity=config.identity, known_hosts=bad))
    with pytest.raises(TunnelError):
        _validated(TunnelConfig(host=config.host, user=config.user, identity=config.identity, known_hosts=config.known_hosts, ssh_port=0))


def test_accepts_numeric_loopback_and_international_domain(config):
    host, _, _ = _validated(TunnelConfig(host='::1', user='editor', identity=config.identity, known_hosts=config.known_hosts))
    assert host == '::1'
    host, _, _ = _validated(TunnelConfig(host='příklad.cz', user='editor', identity=config.identity, known_hosts=config.known_hosts))
    assert host == 'xn--pklad-zsa96e.cz'

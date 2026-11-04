"""Experimental SSH tunnel for a trusted client; never expose NewsRS directly."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


class TunnelError(Exception):
    pass


@dataclass(frozen=True)
class TunnelConfig:
    host: str
    user: str
    identity: Path
    known_hosts: Path
    ssh_port: int = 22
    # Non-default ports are for isolated integration tests; the CLI fixes the
    # application ports so the local browser origin matches the NewsRS server.
    local_port: int = 18765
    server_port: int = 18765


def _host(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 253 or value.startswith('-'):
        raise TunnelError('Neplatná adresa počítače.')
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        pass
    try:
        hostname = value.encode('idna').decode('ascii').lower()
    except UnicodeError:
        raise TunnelError('Neplatná adresa počítače.') from None
    labels = hostname.rstrip('.').split('.')
    if (not labels or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in labels)):
        raise TunnelError('Neplatná adresa počítače.')
    return hostname


def _file(value: Path, description: str) -> str:
    try:
        path = Path(value).expanduser().resolve(strict=True)
        if not path.is_file():
            raise OSError
        result = str(path)
        # OpenSSH parses UserKnownHostsFile as configuration syntax and expands
        # percent tokens. Refuse ambiguous paths rather than reinterpret them.
        if any(ch.isspace() or ch in '%\"\'\\' or ord(ch) < 32 for ch in result):
            raise OSError
        return result
    except (OSError, ValueError, RuntimeError, TypeError):
        raise TunnelError(f'{description} nebyl nalezen nebo má nepodporovanou cestu.') from None


def _validated(config: TunnelConfig):
    host = _host(config.host)
    if not isinstance(config.user, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,63}', config.user):
        raise TunnelError('Neplatné uživatelské jméno SSH.')
    for port in (config.ssh_port, config.local_port, config.server_port):
        if type(port) is not int or not 1 <= port <= 65535:
            raise TunnelError('Neplatné číslo portu.')
    return host, _file(config.identity, 'Soukromý klíč'), _file(config.known_hosts, 'Seznam ověřených serverů')


def _command(config: TunnelConfig, ssh: str, control: str) -> list[str]:
    host, key, known = _validated(config)
    options = [
        'StrictHostKeyChecking=yes', 'UserKnownHostsFile=' + known,
        'GlobalKnownHostsFile=' + os.devnull, 'UpdateHostKeys=no', 'VerifyHostKeyDNS=no',
        'CheckHostIP=no', 'CanonicalizeHostname=no', 'IdentitiesOnly=yes',
        'PreferredAuthentications=publickey', 'PasswordAuthentication=no',
        'KbdInteractiveAuthentication=no', 'GSSAPIAuthentication=no', 'HostbasedAuthentication=no',
        'ForwardAgent=no', 'ForwardX11=no', 'GatewayPorts=no', 'PermitLocalCommand=no',
        'ExitOnForwardFailure=yes', 'ControlMaster=yes', 'ControlPersist=no',
        'ServerAliveInterval=15', 'ServerAliveCountMax=3', 'ConnectTimeout=10',
    ]
    command = [ssh, '-F', os.devnull, '-N', '-T', '-S', control, '-i', key,
               '-p', str(config.ssh_port), '-l', config.user]
    for option in options:
        command.extend(['-o', option])
    command.extend(['-L', f'127.0.0.1:{config.local_port}:127.0.0.1:{config.server_port}', '--', host])
    return command


def _control_check(ssh: str, control: str, config: TunnelConfig) -> bool:
    try:
        result = subprocess.run([ssh, '-F', os.devnull, '-S', control, '-O', 'check',
                                 '-p', str(config.ssh_port), '-l', config.user, '--', _host(config.host)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=2, check=False)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _healthy(port: int) -> bool:
    try:
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        with opener.open(f'http://127.0.0.1:{port}/api/v1/health', timeout=3) as response:
            data = response.read(4097)
            if response.status != 200 or len(data) > 4096:
                return False
            result = json.loads(data)
            return isinstance(result, dict) and result.get('status') == 'ok' and result.get('service') == 'newsrs-backend'
    except (OSError, URLError, ValueError, UnicodeError):
        return False


@contextmanager
def open_tunnel(config: TunnelConfig, *, readiness_timeout: float = 90):
    """Open one foreground SSH master, yielding only after forwarding and health checks."""
    _validated(config)
    ssh = shutil.which('ssh')
    if not ssh:
        raise TunnelError('Klient OpenSSH není dostupný.')
    with tempfile.TemporaryDirectory(prefix='newsrs-ssh-') as directory:
        control = str(Path(directory) / 'control')
        if len(os.fsencode(control)) > 100 or any(ch.isspace() or ch in '%"\'\\' for ch in control):
            raise TunnelError('Dočasnou složku nelze použít pro bezpečné ovládání SSH.')
        try:
            process = subprocess.Popen(_command(config, ssh, control))
        except OSError:
            raise TunnelError('Klienta OpenSSH nelze spustit.') from None
        try:
            deadline = time.monotonic() + readiness_timeout
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise TunnelError('SSH spojení se nepodařilo navázat; zkontrolujte výpis OpenSSH.')
                if _control_check(ssh, control, config):
                    if process.poll() is not None or not _healthy(config.local_port) or process.poll() is not None:
                        raise TunnelError('Tunel vznikl, ale vzdálená místní služba NewsRS neodpovídá.')
                    yield process
                    return
                time.sleep(0.1)
            raise TunnelError('Navázání SSH spojení překročilo časový limit.')
        finally:
            if process.poll() is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Připojit se přes SSH k místně spuštěnému NewsRS na důvěryhodném počítači.')
    parser.add_argument('--host', required=True, help='Ověřený název nebo IP adresa vzdáleného počítače.')
    parser.add_argument('--user', required=True, help='Uživatelský účet SSH na vzdáleném počítači.')
    parser.add_argument('--identity', type=Path, required=True, help='Soukromý klíč povolený pro tento účet.')
    parser.add_argument('--known-hosts', type=Path, required=True, help='Soubor s předem ověřeným klíčem serveru.')
    parser.add_argument('--ssh-port', type=int, default=22, help='Port SSH serveru (výchozí 22).')
    args = parser.parse_args(argv)
    config = TunnelConfig(host=args.host, user=args.user, identity=args.identity,
                          known_hosts=args.known_hosts, ssh_port=args.ssh_port)
    try:
        with open_tunnel(config) as process:
            print('Spojení je navázáno. Pokud je zapnuté přihlášení NewsRS, otevřete http://newsrs.localhost:18765/; jinak http://127.0.0.1:18765/.', flush=True)
            print('Přístup sdílejí místní uživatelé tohoto počítače. Ukončete jej pomocí Ctrl+C a zavřete kartu.', flush=True)
            return process.wait()
    except TunnelError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('\nSpojení bylo ukončeno. Zavřete kartu NewsRS.', flush=True)
        return 130


if __name__ == '__main__':
    sys.exit(main())

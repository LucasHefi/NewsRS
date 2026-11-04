"""Experimental one-shot, Linux-isolated text provider plugin contract.

Only explicitly pinned Python source with the selected-text grant is supported.
This is not a general package installer or a security guarantee for hostile code.
"""
import argparse
import asyncio
from contextlib import ExitStack
from dataclasses import dataclass
try:
    import fcntl
except ImportError:  # The runtime must fail closed on non-Linux systems.
    fcntl = None
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import stat
import sys
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from newsrs.llm_contract import PreparedInput, ProviderError, ProviderFailure, ProviderRequest, ProviderResult, execute_provider
from newsrs import plugin_flatpak, vst3_flatpak

MAX_MANIFEST = 16 * 1024
MAX_CODE = 1024 * 1024
MAX_INPUT = 2 * 1024 * 1024
MAX_OUTPUT = 256 * 1024
SHA256 = re.compile(r'[a-f0-9]{64}\Z', re.ASCII)


def runtime_available():
    """Cheap preflight only; successful isolation is checked when launching."""
    if not sys.platform.startswith('linux') or fcntl is None or not hasattr(os, 'memfd_create'):
        return False
    if vst3_flatpak.in_flatpak():
        return plugin_flatpak.available()
    return all(os.path.isfile(path) and os.access(path, os.X_OK)
               for path in ('/usr/bin/bwrap', '/usr/bin/prlimit', '/usr/bin/python3'))


class Manifest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    manifest_version: int
    protocol_version: str
    plugin_id: str = Field(pattern=r'^[a-z][a-z0-9-]{1,62}$')
    version: str = Field(max_length=64, pattern=r'^[0-9]+\.[0-9]+\.[0-9]+$')
    kind: str
    entrypoint: str = Field(pattern=r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\.py$')
    entrypoint_sha256: str
    capabilities: list[str]
    permissions: list[str]

    @field_validator('manifest_version')
    @classmethod
    def supported_manifest(cls, value):
        if value != 1: raise ValueError('unsupported manifest')
        return value

    @field_validator('protocol_version')
    @classmethod
    def supported_protocol(cls, value):
        if value != '1.0': raise ValueError('unsupported protocol')
        return value

    @field_validator('kind')
    @classmethod
    def supported_kind(cls, value):
        if value != 'text-provider': raise ValueError('unsupported kind')
        return value

    @field_validator('entrypoint_sha256')
    @classmethod
    def valid_digest(cls, value):
        if not SHA256.fullmatch(value): raise ValueError('invalid digest')
        return value

    @field_validator('capabilities')
    @classmethod
    def supported_capabilities(cls, value):
        if value != ['text.generate']: raise ValueError('unsupported capability')
        return value

    @field_validator('permissions')
    @classmethod
    def supported_permissions(cls, value):
        if value != ['selected_text']: raise ValueError('unsupported permission')
        return value


class PluginOutput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    text: str = Field(min_length=1, max_length=20000)
    model: str = Field(min_length=1, max_length=200)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0, le=8192)

    @field_validator('text', 'model')
    @classmethod
    def safe_content(cls, value):
        if not value.strip() or any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError('invalid plugin output')
        return value


class PluginResponse(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    protocol_version: str
    plugin_id: str
    request_id: str
    status: str
    result: PluginOutput


def _read_regular(directory_fd: int, name: str, maximum: int) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
            raise ValueError('invalid file')
        chunks = bytearray()
        while len(chunks) <= maximum:
            block = os.read(fd, min(65536, maximum + 1 - len(chunks)))
            if not block: break
            chunks.extend(block)
        if not 0 < len(chunks) <= maximum: raise ValueError('invalid file size')
        return bytes(chunks)
    finally:
        os.close(fd)


@dataclass(frozen=True)
class PluginTextProvider:
    manifest_path: Path
    approved_manifest_sha256: str
    grants: frozenset[str]

    def _load(self):
        if not sys.platform.startswith('linux') or SHA256.fullmatch(self.approved_manifest_sha256) is None:
            raise ValueError('unsupported environment or digest')
        directory_fd = os.open(self.manifest_path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            manifest_bytes = _read_regular(directory_fd, self.manifest_path.name, MAX_MANIFEST)
            if sha256(manifest_bytes).hexdigest() != self.approved_manifest_sha256:
                raise ValueError('manifest differs from approval')
            manifest = Manifest.model_validate_json(manifest_bytes)
            if self.grants != frozenset(manifest.permissions):
                raise ValueError('required permissions are not granted')
            code = _read_regular(directory_fd, manifest.entrypoint, MAX_CODE)
            if sha256(code).hexdigest() != manifest.entrypoint_sha256:
                raise ValueError('plugin source differs from manifest')
            return manifest, code
        finally:
            os.close(directory_fd)
    async def generate(self, request: ProviderRequest) -> ProviderResult:
        with ExitStack() as stack:
            process = None
            try:
                if (not isinstance(request.input.system_instruction, str) or not isinstance(request.input.source_message, str)
                        or len(request.input.system_instruction) > 13000 or len(request.input.source_message) > MAX_INPUT):
                    raise ValueError('invalid input')
                manifest, code = self._load()
                request_id = str(uuid4())
                payload = json.dumps({'protocol_version': '1.0', 'plugin_id': manifest.plugin_id, 'request_id': request_id,
                    'capability': 'text.generate', 'grants': ['selected_text'], 'input': {'model': request.model,
                    'system_instruction': request.input.system_instruction, 'source_message': request.input.source_message,
                    'max_output_tokens': request.max_output_tokens}}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                if len(payload) > MAX_INPUT: raise ValueError('input too large')
                if vst3_flatpak.in_flatpak():
                    source, marker, digest = stack.enter_context(plugin_flatpak.snapshot(code))
                    sentinel = stack.enter_context(plugin_flatpak.sentinel())
                    port = sentinel.getsockname()[1]
                    if not await plugin_flatpak.negative_controls(source, marker, digest, port):
                        raise ValueError('plugin isolation control failed')
                    command = plugin_flatpak.command(source, marker, digest, port)
                    pass_fds = ()
                else:
                    fd = os.memfd_create('newsrs-plugin', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
                    stack.callback(os.close, fd)
                    view = memoryview(code)
                    while view:
                        written = os.write(fd, view)
                        if written <= 0: raise OSError('cannot stage plugin')
                        view = view[written:]
                    os.lseek(fd, 0, os.SEEK_SET)
                    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SEAL | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_WRITE)
                    command = ['/usr/bin/bwrap', '--unshare-user', '--unshare-all', '--disable-userns', '--die-with-parent',
                        '--ro-bind', '/usr', '/usr', '--ro-bind', '/lib', '/lib', '--ro-bind', '/lib64', '/lib64',
                        '--ro-bind', '/etc/ld.so.cache', '/etc/ld.so.cache', '--proc', '/proc', '--dev', '/dev',
                        '--dir', '/work', '--ro-bind-data', str(fd), '/plugin.py', '--remount-ro', '/', '--chdir', '/work',
                        '--clearenv', '--setenv', 'PATH', '/usr/bin:/bin', '/usr/bin/prlimit',
                        '--as=536870912', '--fsize=8388608', '--nofile=64', '--core=0', '--',
                        '/usr/bin/python3', '-I', '-S', '-B', '/plugin.py']
                    pass_fds = (fd,)
                process = await asyncio.create_subprocess_exec(*command, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, pass_fds=pass_fds, start_new_session=True)
            except (OSError, ValueError, TypeError, ValidationError, AttributeError, TimeoutError):
                raise ProviderError(ProviderFailure.CONFIGURATION) from None

            async def exchange():
                process.stdin.write(payload)
                await process.stdin.drain()
                process.stdin.close()
                output = bytearray()
                while True:
                    chunk = await process.stdout.read(min(65536, MAX_OUTPUT + 1 - len(output)))
                    if not chunk: break
                    output.extend(chunk)
                    if len(output) > MAX_OUTPUT: raise ValueError('output too large')
                if await process.wait() != 0: raise ValueError('plugin failed')
                response = PluginResponse.model_validate_json(bytes(output))
                if (response.protocol_version != '1.0' or response.plugin_id != manifest.plugin_id
                        or response.request_id != request_id or response.status != 'ok'
                        or (response.result.output_tokens is not None and response.result.output_tokens > request.max_output_tokens)):
                    raise ValueError('plugin response identity mismatch')
                return ProviderResult(response.result.text, response.result.model, response.result.input_tokens, response.result.output_tokens)

            try:
                return await asyncio.wait_for(exchange(), timeout=request.timeout_seconds)
            except TimeoutError:
                raise ProviderError(ProviderFailure.TIMEOUT) from None
            except (OSError, ValueError, ValidationError, BrokenPipeError):
                raise ProviderError(ProviderFailure.REMOTE) from None
            finally:
                if process is not None:
                    await plugin_flatpak.stop(process)


def _configured_at(raw: str):
    if len(raw) > 4096 or not os.path.isabs(raw):
        raise ValueError('invalid configured manifest')
    path = Path(raw)
    directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        manifest_bytes = _read_regular(directory_fd, path.name, MAX_MANIFEST)
    finally:
        os.close(directory_fd)
    digest = sha256(manifest_bytes).hexdigest()
    provider = PluginTextProvider(path, digest, frozenset({'selected_text'}))
    manifest, _ = provider._load()
    return manifest, digest, provider


def configured_plugin():
    """Inspect the legacy single manifest without executing its code."""
    raw = os.environ.get('NEWSRS_TEXT_PLUGIN_MANIFEST', '')
    return _configured_at(raw) if raw else None


def _environment_plugins():
    """Inspect operator-specified manifests without executing them.

    A duplicate identity or an invalid entry invalidates the complete list:
    otherwise the operator and user could disagree about which code is selected.
    """
    raw = os.environ.get('NEWSRS_TEXT_PLUGIN_MANIFESTS', '')
    if len(raw) > 32768:
        raise ValueError('invalid configured manifest list')
    if raw:
        try:
            paths = json.loads(raw)
        except (ValueError, RecursionError):
            raise ValueError('invalid configured manifest list') from None
        if not isinstance(paths, list) or any(not isinstance(item, str) or not item for item in paths):
            raise ValueError('invalid configured manifest list')
    else:
        paths = []
    legacy = configured_plugin()
    if len(paths) + int(legacy is not None) > 8:
        raise ValueError('too many configured manifests')
    items = ([legacy] if legacy is not None else []) + [_configured_at(path) for path in paths]
    identifiers = [item[0].plugin_id for item in items]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError('duplicate plugin identity')
    return items


def configured_plugins():
    """Combine operator and user-registered manifests, failing on ambiguity."""
    from newsrs.plugin_registry import managed_plugins
    items = _environment_plugins()
    managed, _invalid = managed_plugins()
    items += managed
    identifiers = [item[0].plugin_id for item in items]
    if len(items) > 8 or len(identifiers) != len(set(identifiers)):
        raise ValueError('duplicate or too many plugin identities')
    return items


def main():
    parser = argparse.ArgumentParser(description='Experimentální lokální host textového pluginu.')
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--allow-selected-text', action='store_true', help='Předat výslovně zadané zprávy a pokyny tomuto pluginu.')
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT: raise ValueError
        value = json.loads(raw)
        if not isinstance(value, dict) or set(value) != {'model', 'system_instruction', 'source_message', 'max_output_tokens', 'timeout_seconds'}:
            raise ValueError
        request = ProviderRequest(model=value['model'], input=PreparedInput(value['system_instruction'], value['source_message']),
            max_output_tokens=value['max_output_tokens'], timeout_seconds=value['timeout_seconds'])
        grants = frozenset({'selected_text'}) if args.allow_selected_text else frozenset()
        provider = PluginTextProvider(args.manifest, args.manifest_sha256, grants)
        result = asyncio.run(execute_provider(provider, request))
        print(json.dumps({'text': result.text, 'model': result.model, 'input_tokens': result.input_tokens,
                          'output_tokens': result.output_tokens}, ensure_ascii=False))
        return 0
    except (ValueError, TypeError, KeyError, UnicodeError, ProviderError):
        print('Plugin nelze bezpečně spustit nebo nedokončil požadavek.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

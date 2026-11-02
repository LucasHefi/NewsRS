"""Local stdio MCP bridge to the independently scoped NewsRS audio API."""
import base64
import json
import os
import re
from uuid import UUID

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from typing import Annotated, TypedDict

CHUNK = 256 * 1024
MAX_AUDIO = 512 * 1024**2
MAX_PLAYLIST = 4 * 1024**2
HASH = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)
CONTENT_RANGE = re.compile(r'bytes (\d+)-(\d+)/(\d+)\Z', re.ASCII)

mcp = MCPServer('NewsRS local audio', version='0.1.0', instructions=(
    'Místní čtecí přístup k playlistu a schválenému audiu. Skladbu sestavte po částech; '
    'od druhé části vždy uveďte kontrolní součet první části. Nejde o řízení vysílání.'))
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


class PlaylistItem(TypedDict):
    id: str
    artifact_id: str
    title: str
    source_title: str
    article_title: str
    duration_seconds: float
    approved: bool
    source_current: bool
    lyric_current: bool
    file_present: bool


class PlaylistResult(TypedDict):
    revision: int
    entries: list[PlaylistItem]


class AudioChunk(TypedDict):
    offset: int
    bytes: int
    total_bytes: int
    sha256: str
    base64: str
    next_offset: int | None


def _config(scope: str):
    token = os.environ.get('NEWSRS_AGENT_' + scope + '_TOKEN', '')
    if TOKEN.fullmatch(token) is None:
        raise ToolError('Token pro požadované oprávnění není dostupný nebo platný.')
    raw_port = os.environ.get('NEWSRS_AGENT_AUDIO_PORT', '18766')
    if not raw_port.isascii() or not raw_port.isdecimal() or len(raw_port) > 5 or not 1 <= int(raw_port) <= 65535:
        raise ToolError('Místní port služby není platný.')
    return token, int(raw_port)


def _check_response(response: httpx.Response):
    if response.status_code == 401:
        raise ToolError('Token nebyl přijat.')
    if response.status_code == 403:
        raise ToolError('Token nemá potřebné oprávnění nebo není povolen místní přístup.')
    if response.status_code == 404:
        raise ToolError('Položka již není dostupná.')
    if response.status_code == 409:
        raise ToolError('Položka, její zdroj nebo soubor neprošly kontrolou.')
    if response.status_code == 416:
        raise ToolError('Požadovaný rozsah není dostupný.')
    if response.status_code >= 300:
        raise ToolError('Místní služba požadavek odmítla nebo není dostupná.')
    if response.headers.get('content-encoding', 'identity').lower() != 'identity':
        raise ToolError('Odpověď místní služby není platná.')


def _bytes(response: httpx.Response, maximum: int) -> bytes:
    result = bytearray()
    for block in response.iter_raw():
        if len(result) + len(block) > maximum:
            raise ToolError('Odpověď místní služby je příliš velká.')
        result.extend(block)
    return bytes(result)


def _request(scope: str, path: str, headers: dict[str, str], read):
    token, port = _config(scope)
    try:
        timeout = httpx.Timeout(connect=3, read=180, write=5, pool=3)
        with httpx.Client(base_url=f'http://127.0.0.1:{port}', trust_env=False, follow_redirects=False, timeout=timeout) as client:
            with client.stream('GET', path, headers={'Authorization': 'Bearer ' + token, 'Accept-Encoding': 'identity', **headers}) as response:
                _check_response(response)
                return read(response)
    except ToolError:
        raise
    except (httpx.HTTPError, httpx.StreamError, ValueError, TypeError, UnicodeError, RecursionError):
        raise ToolError('Místní službu se nepodařilo bezpečně přečíst.') from None


@mcp.tool(annotations=READ_ONLY)
def playlist_list() -> PlaylistResult:
    """Načte aktuální místní playlist; vyžaduje samostatný token pro seznam."""
    def read(response):
        if response.status_code != 200:
            raise ToolError('Odpověď playlistu není platná.')
        value = json.loads(_bytes(response, MAX_PLAYLIST))
        if not isinstance(value, dict) or type(value.get('revision')) is not int or not isinstance(value.get('entries'), list) or len(value['entries']) > 1000:
            raise ToolError('Odpověď playlistu není platná.')
        return value
    return _request('PLAYLIST', '/api/v1/playlist', {}, read)


@mcp.tool(annotations=READ_ONLY)
def audio_read_chunk(entry_id: str, offset: Annotated[int, Field(strict=True, ge=0, lt=MAX_AUDIO)] = 0,
                     length: Annotated[int, Field(strict=True, ge=1, le=CHUNK)] = CHUNK,
                     expected_sha256: str | None = None) -> AudioChunk:
    """Načte nejvýše 256 KiB schváleného WAV jako base64; další části vyžadují sha256 první části."""
    try:
        valid_id = str(UUID(entry_id)) == entry_id
    except (ValueError, TypeError, AttributeError):
        valid_id = False
    if not valid_id or (expected_sha256 is not None and HASH.fullmatch(expected_sha256) is None) or (offset > 0 and expected_sha256 is None):
        raise ToolError('Identifikátor nebo kontrolní součet není platný.')
    headers = {'Range': f'bytes={offset}-{offset + length - 1}'}
    if expected_sha256 is not None:
        headers['If-Range'] = f'"{expected_sha256}"'

    def read(response):
        etag = response.headers.get('etag', '')
        match = CONTENT_RANGE.fullmatch(response.headers.get('content-range', ''))
        digest = etag[1:-1] if len(etag) == 66 and etag.startswith('"') and etag.endswith('"') else ''
        if response.status_code != 206 or not match or HASH.fullmatch(digest) is None or (expected_sha256 is not None and digest != expected_sha256):
            raise ToolError('Skladba se změnila nebo odpověď rozsahu není platná.')
        start, end, total = map(int, match.groups())
        if not 0 < total <= MAX_AUDIO or start != offset or end != min(offset + length, total) - 1 or end < start:
            raise ToolError('Odpověď rozsahu není platná.')
        actual = end - start + 1
        if response.headers.get('content-length') != str(actual):
            raise ToolError('Velikost odpovědi není platná.')
        data = _bytes(response, actual)
        if len(data) != actual:
            raise ToolError('Přenos skladby je neúplný.')
        return {'offset': start, 'bytes': actual, 'total_bytes': total, 'sha256': digest,
                'base64': base64.b64encode(data).decode('ascii'), 'next_offset': end + 1 if end + 1 < total else None}
    return _request('AUDIO', f'/api/v1/playlist/entries/{entry_id}/audio', headers, read)


if __name__ == '__main__':
    import logging
    logging.getLogger('httpx').setLevel(logging.WARNING)
    mcp.run(transport='stdio')

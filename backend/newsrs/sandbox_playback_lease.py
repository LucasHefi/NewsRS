"""Private Unix-socket playback lease for the optional coordinated live stream."""
import http.client
import json
import re
import time

from sandbox_audio_bridge import TOKEN, UnixConnection


class LeaseProblem(Exception):
    def __init__(self, kind):
        self.kind = kind


class PlaybackLease:
    def __init__(self, socket_path, scope_token):
        self.socket_path = socket_path
        self.scope_token = scope_token
        self.token = None
        self.reported = object()
        self.next_heartbeat = 0.0

    def _post(self, endpoint, payload=None):
        connection = UnixConnection(self.socket_path)
        connection.timeout = 2
        try:
            body = b'' if payload is None else json.dumps(payload, separators=(',', ':')).encode('ascii')
            connection.request('POST', '/api/v1/playback/lease/' + endpoint, body=body,
                headers={'Authorization':'Bearer ' + self.scope_token, 'Host':'127.0.0.1',
                         'Content-Type':'application/json', 'Connection':'close'})
            response = connection.getresponse()
            if response.status == 409:
                if endpoint == 'acquire': raise LeaseProblem('busy')
                if response.getheader('X-NewsRS-Playback-Error') == 'not_playable': raise LeaseProblem('not_playable')
                raise LeaseProblem('lost')
            lengths = response.headers.get_all('Content-Length', [])
            if (response.status != 200 or response.getheader('Transfer-Encoding') is not None
                    or response.getheader('Content-Type', '').split(';', 1)[0].lower() != 'application/json'
                    or len(lengths) != 1 or not re.fullmatch(r'\d{1,4}', lengths[0])
                    or not 0 < int(lengths[0]) <= 4096):
                raise LeaseProblem('unavailable')
            length = int(lengths[0]); raw = response.read(length + 1)
            if len(raw) != length:
                raise LeaseProblem('unavailable')
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise LeaseProblem('unavailable')
            return result
        except (OSError, ValueError, TypeError, RecursionError, UnicodeError, http.client.HTTPException):
            raise LeaseProblem('unavailable') from None
        finally:
            connection.close()

    def acquire(self):
        result = self._post('acquire')
        token = result.get('token')
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise LeaseProblem('unavailable')
        self.token = token
        if type(result.get('valid_for_seconds')) is not int or not 12 <= result['valid_for_seconds'] <= 120:
            self.close()
            raise LeaseProblem('unavailable')

    def report(self, entry_id):
        now = time.monotonic()
        if entry_id == self.reported and now < self.next_heartbeat:
            return
        if self.token is None:
            raise LeaseProblem('lost')
        try:
            result = self._post('heartbeat', {'token':self.token, 'entry_id':entry_id})
        except LeaseProblem as error:
            if error.kind == 'not_playable':
                self.reported = object(); self.next_heartbeat = 0.0
            raise
        if type(result.get('valid_for_seconds')) is not int or not 12 <= result['valid_for_seconds'] <= 120:
            raise LeaseProblem('unavailable')
        self.reported = entry_id
        self.next_heartbeat = time.monotonic() + min(4.0, result['valid_for_seconds'] / 4)

    def close(self):
        token, self.token = self.token, None
        if token is not None:
            try:
                self._post('release', {'token':token})
            except LeaseProblem:
                # A lost lease cannot be safely recreated or released blindly.
                pass


class PipePlaybackLease(PlaybackLease):
    """Use the same lease lifecycle with an already authenticated pipe client.

    Authentication and ownership of the pipe and peer remain the caller's
    responsibility. A failed client session must not be reused.
    """
    def __init__(self, client, scope_token):
        super().__init__(None, scope_token)
        self.client = client

    def _post(self, endpoint, payload=None):
        if endpoint not in ('acquire', 'heartbeat', 'release'):
            raise LeaseProblem('unavailable')
        message = {'operation': 'lease_' + endpoint,
                   'headers': {'authorization': 'Bearer ' + self.scope_token}}
        if payload is not None:
            message['body'] = payload
        body = bytearray()
        def consume(chunk):
            if len(body) + len(chunk) > 4096:
                raise ValueError('Lease response too large')
            body.extend(chunk)
        try:
            response = self.client.request(message, consume)
            if response.status == 409:
                if endpoint == 'acquire': raise LeaseProblem('busy')
                if response.headers.get('x-newsrs-playback-error') == 'not_playable':
                    raise LeaseProblem('not_playable')
                raise LeaseProblem('lost')
            length = response.headers.get('content-length', '')
            if (response.status != 200
                    or response.headers.get('content-type', '').split(';', 1)[0].lower() != 'application/json'
                    or not re.fullmatch(r'\d{1,4}', length)
                    or not 0 < int(length) <= 4096 or len(body) != int(length)):
                raise LeaseProblem('unavailable')
            result = json.loads(body)
            if not isinstance(result, dict):
                raise LeaseProblem('unavailable')
            return result
        except (OSError, ValueError, TypeError, RecursionError, UnicodeError):
            raise LeaseProblem('unavailable') from None

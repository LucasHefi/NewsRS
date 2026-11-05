import base64
import io
import threading
from uuid import uuid4

import pytest

from newsrs.pipe_framing import write_frame
from newsrs.windows_audio_pipe_api import PipeRequestError
from newsrs.windows_audio_pipe_client import AudioPipeClient


def encode(*messages):
    stream = io.BytesIO()
    for message in messages: write_frame(stream.write, message)
    return stream.getvalue()


def request():
    return {'operation': 'audio', 'entry_id': str(uuid4()), 'headers': {'authorization': 'Bearer ' + 'a' * 43}}


def client_with(data):
    incoming, outgoing = io.BytesIO(data), io.BytesIO()
    client = AudioPipeClient(lambda n: incoming.read(min(n, 7)), lambda value: outgoing.write(value[:9]))
    return client, outgoing


def test_client_streams_bounded_partial_io_and_checks_length():
    chunks = [b'a' * 8192, b'b' * 1024]
    frames = [{'status':200, 'headers':{'content-length':str(sum(map(len, chunks))), 'content-type':'audio/wav'}}]
    frames += [{'data':base64.b64encode(chunk).decode(), 'end':False} for chunk in chunks]
    frames += [{'data':'', 'end':True}]
    client, outgoing = client_with(encode(*frames))
    received = []
    result = client.request(request(), received.append)
    assert result.status == 200 and result.body_bytes == 9216 and received == chunks
    assert outgoing.getvalue()


@pytest.mark.parametrize('frames', [
    [{'status':200, 'headers':{'content-length':'3'}}, {'data':'YQ==', 'end':False}, {'data':'', 'end':True}],
    [{'status':200, 'headers':{}}, {'data':'invalid!', 'end':False}],
    [{'status':200, 'headers':{}}, {'data':'YQ==', 'end':True}],
    [{'status':200, 'headers':{'unexpected':'x'}}],
])
def test_bad_or_truncated_response_invalidates_session(frames):
    client, _ = client_with(encode(*frames))
    with pytest.raises(PipeRequestError): client.request(request(), lambda _: None)
    with pytest.raises(PipeRequestError, match='no longer usable'): client.request(request(), lambda _: None)


def test_consumer_failure_invalidates_session_but_invalid_request_does_not():
    frames = [{'status':200, 'headers':{}}, {'data':'YQ==', 'end':False}, {'data':'', 'end':True}]
    client, outgoing = client_with(encode(*frames))
    with pytest.raises(PipeRequestError): client.request({'operation':'forbidden'}, lambda _: None)
    assert outgoing.getvalue() == b''
    def fail(_): raise OSError('consumer disconnected')
    with pytest.raises(OSError, match='disconnected'): client.request(request(), fail)
    with pytest.raises(PipeRequestError, match='no longer usable'): client.request(request(), lambda _: None)


def test_head_allows_declared_body_length_but_no_body():
    client, _ = client_with(encode({'status':200, 'headers':{'content-length':'1234'}}, {'data':'', 'end':True}))
    response = client.request({'operation':'audio_head', 'entry_id':str(uuid4())}, lambda _: pytest.fail('HEAD cannot have body'))
    assert response.body_bytes == 0 and response.headers['content-length'] == '1234'


def test_concurrent_requests_wait_until_current_response_is_consumed():
    reply = [{'status':200, 'headers':{'content-length':'1'}},
             {'data':'YQ==', 'end':False}, {'data':'', 'end':True}]
    client, _ = client_with(encode(*(reply + reply)))
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    results = []
    def consume(data):
        entered.set()
        assert release.wait(3)
        results.append(data)
    first = threading.Thread(target=lambda: client.request(request(), consume))
    second = threading.Thread(target=lambda: (client.request(request(), results.append), finished.set()))
    first.start()
    assert entered.wait(3)
    second.start()
    assert not finished.wait(.1)
    release.set()
    first.join(3); second.join(3)
    assert finished.is_set() and results == [b'a', b'a']

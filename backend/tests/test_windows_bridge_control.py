import pytest

from newsrs.windows_bridge_control import dispatch, parse_control


def test_strict_control_messages_and_dispatch():
    identifier = 'a' * 32
    class Server:
        def control_snapshot(self): return {'state':'idle'}
        def request_skip(self, value): return {'state':'accepted', 'id':value}
        def effect_snapshot(self): return {'state':'disabled', 'latency_frames':None, 'clipped_samples':0}
        def effect_control_snapshot(self): return {'state':'inactive'}
        def request_effect_bypass(self, session_id, bypassed): return {'state':'accepted', 'session_id':session_id, 'bypassed':bypassed}
    assert dispatch(Server(), parse_control(b'{"op":"snapshot"}\n')) == {'state':'idle'}
    assert dispatch(Server(), parse_control(b'{"op":"effect"}\n')) == {'state':'disabled', 'latency_frames':None, 'clipped_samples':0}
    assert dispatch(Server(), parse_control(b'{"op":"effect-control"}\n')) == {'state':'inactive'}
    assert dispatch(Server(), parse_control(('{"op":"skip","playback_id":"' + identifier + '"}\n').encode())) == {'state':'accepted', 'id':identifier}
    assert dispatch(Server(), parse_control(('{"op":"effect-bypass","session_id":"' + identifier + '","bypassed":true}\n').encode())) == {'state':'accepted', 'session_id':identifier, 'bypassed':True}
    for raw in (b'{"op":"skip","playback_id":"bad"}\n', b'{"op":"snapshot","op":"skip"}\n',
                b'{"op":"effect-bypass"}\n', ('{"op":"effect-bypass","session_id":"'+identifier+'","bypassed":1}\n').encode(), b'{"op":"effect","extra":true}\n', b'{"op":"snapshot"}', b'{}' * 1024 + b'\n'):
        with pytest.raises(ValueError): parse_control(raw)

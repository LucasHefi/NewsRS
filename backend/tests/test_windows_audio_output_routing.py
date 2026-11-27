
import pytest

from newsrs.linux_audio_monitor import monitor_target
from newsrs.linux_audio_output import Selection, _windows_status
from newsrs.linux_pulse import PulseError
from newsrs.windows_audio_output import CABLE_OWNER, CAPTURE, RENDER, Connection


CABLE = '{0.0.0.00000000}.{A33C9C07-EA5B-46FB-8EDB-35B402142020}'
SPEAKERS = '{0.0.0.00000000}.{7A0A8D45-E660-4FD1-953D-D6DFFEE0D52D}'


@pytest.fixture
def devices(monkeypatch):
    connection = Connection()
    endpoints = {
        RENDER: [(SPEAKERS, 'USB reproduktory', '', 1),
                 (CABLE, 'CABLE Input (VB-Audio Virtual Cable)', '', 1)],
        CAPTURE: [('capture', 'CABLE Output (VB-Audio Virtual Cable)', '', 4)],
    }
    monkeypatch.setattr(connection, '_endpoints', endpoints.__getitem__)
    return connection, endpoints


def test_windows_reports_cable_as_obs_and_never_offers_it_as_a_monitor(devices):
    connection, _ = devices
    sinks = connection.sinks()
    status = _windows_status(sinks, CABLE)
    assert status['virtual'] == 'ready'
    assert status['obs_source'] == 'CABLE Output (VB-Audio Virtual Cable)'
    assert status['obs_output'] == Selection(selected=CABLE).selected
    assert status['devices'][1]['kind'] == 'obs'
    assert monitor_target(sinks, SPEAKERS, CABLE).name == SPEAKERS
    with pytest.raises(PulseError):
        monitor_target(sinks, CABLE, SPEAKERS)


def test_windows_remembers_missing_endpoint_without_selecting_speakers(devices):
    connection, endpoints = devices
    endpoints[RENDER].pop()
    status = _windows_status(connection.sinks(), CABLE)
    assert status['state'] == 'missing'
    assert status['virtual'] == 'absent'
    assert status['selected'] == CABLE
    assert status['obs_source'] is None


def test_windows_refuses_incomplete_cable_before_opening_wasapi(devices):
    connection, endpoints = devices
    endpoints[CAPTURE].clear()
    cable = next(sink for sink in connection.sinks() if sink.owner == CABLE_OWNER)
    assert _windows_status([cable], CABLE)['virtual'] == 'absent'
    with pytest.raises(PulseError, match='CABLE Output'), connection.playback(cable):
        pytest.fail('An incomplete VB-CABLE pair must remain silent')

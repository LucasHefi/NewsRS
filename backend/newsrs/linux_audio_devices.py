"""Identify usable outputs and provision only the NewsRS virtual sink."""
import re
import time

from newsrs.linux_pulse import PCM_RATE, PulseError, Sink


VIRTUAL_ID = 'newsrs_obs'
VIRTUAL_LABEL = 'NewsRS → OBS'
OWNER = 'org.newsrs.AudioOutput.v1'
SINK_ID = r'[A-Za-z0-9_.:-]{1,255}'
NULL_SINK_ARGS = (
    f'sink_name={VIRTUAL_ID} rate={PCM_RATE} channels=2 channel_map=front-left,front-right '
    f'sink_properties="device.description=NewsRS_OBS priority.session=-10000 newsrs.output.owner={OWNER}"'
).encode()

def _own_virtual(sink: Sink) -> bool:
    return sink.name == VIRTUAL_ID and sink.owner == OWNER and sink.monitor == f'{VIRTUAL_ID}.monitor'


def _usable(sink: Sink) -> bool:
    return bool(re.fullmatch(SINK_ID, sink.name) and sink.name != 'auto_null'
                and (sink.name != VIRTUAL_ID or _own_virtual(sink)))


def _ensure_virtual(pulse):
    sinks = pulse.sinks()
    existing = next((sink for sink in sinks if sink.name == VIRTUAL_ID), None)
    if existing is not None:
        if not _own_virtual(existing):
            raise PulseError('Název virtuálního výstupu už používá jiné zařízení.')
        return
    before = pulse.server()[1]
    if not any(sink.name == before and _usable(sink) for sink in sinks):
        raise PulseError('Nejprve nastavte jiný dostupný systémový výstup. Virtuální výstup NewsRS má sloužit pro OBS.')
    index = pulse.load_null_sink(NULL_SINK_ARGS)
    try:
        deadline = time.monotonic() + 1.0
        while not any(_own_virtual(sink) for sink in pulse.sinks()):
            if time.monotonic() >= deadline:
                raise PulseError('Vytvořený virtuální výstup se v PipeWire neobjevil.')
            time.sleep(0.04)
        # Wait for WirePlumber to reevaluate the default after adding the sink.
        time.sleep(0.20)
        if pulse.server()[1] != before:
            raise PulseError('Systémový výchozí výstup se mezitím změnil. Zkuste akci znovu.')
    except PulseError:
        pulse.unload_module(index)
        raise

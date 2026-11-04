"""Serve one inherited live PCM channel with one isolated VST3 at a time."""
from contextlib import ExitStack
import hmac
import socket
import struct

from newsrs.sandbox_live_vst3 import MAX_PACKET, MAX_PCM
from newsrs.vst3_live_pcm import Vst3LivePCM
from newsrs.vst3_snapshot import stage_vst3


def serve_live_vst3(channel, config):
    """Block until the bridge closes; errors terminate this private channel.

    Config is supplied by the local backend, not the listening media client.
    Each connection stages the exact confirmed bundle again and gets a fresh
    effect state. Nothing is silently bypassed if staging or processing fails.
    """
    stack = None
    effect = None
    try:
        while True:
            packet, _, flags, _ = channel.recvmsg(MAX_PACKET)
            if not packet:
                return
            if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC):
                raise ValueError('truncated packet')
            if packet == b'B' and effect is None:
                stack = ExitStack()
                snapshot = stack.enter_context(stage_vst3(config['host_path'], config['plugin_path']))
                if not hmac.compare_digest(snapshot['signature'], config['snapshot_signature']):
                    raise ValueError('changed snapshot')
                effect = stack.enter_context(Vst3LivePCM(snapshot['host'], snapshot['plugin'], config['class_id'],
                                                          parameters=config['parameters']))
                response = b'B' + struct.pack('<I', effect.latency_frames)
            elif packet[:1] == b'P' and effect is not None and 0 < len(packet) - 1 <= MAX_PCM and (len(packet) - 1) % 4 == 0:
                result = effect.process(packet[1:])
                if len(result) != len(packet) - 1:
                    raise ValueError('invalid effect output')
                response = b'P' + struct.pack('<Q', effect.clipped_samples) + result
            elif packet == b'E' and effect is not None:
                stack.close()
                stack = None
                effect = None
                response = b'E'
            else:
                raise ValueError('invalid effect operation')
            if channel.send(response) != len(response):
                raise OSError('short packet')
    except Exception:
        try:
            channel.send(b'X')
        except OSError:
            pass
    finally:
        if stack is not None:
            stack.close()
        channel.close()

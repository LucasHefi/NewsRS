"""Arguments shared by the HLS bridge and its local encoder preflight."""


def hls_encode_command(executable, offset_frames):
    offset = f'{offset_frames / 48000:.6f}'
    return [str(executable), '-nostdin', '-v', 'error', '-protocol_whitelist', 'pipe',
            '-f', 'wav', '-i', 'pipe:0', '-vn', '-sn', '-dn', '-c:a', 'aac',
            '-b:a', '160k', '-muxdelay', '0', '-output_ts_offset', offset,
            '-f', 'mpegts', 'pipe:1']

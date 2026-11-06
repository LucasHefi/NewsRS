import struct

import pytest

from newsrs.vst3_process import Vst3Error
from newsrs.windows_vst3_scan import parse_classes


def entry(identifier='a'*32, name='Stereo'):
    values = [name.encode(), b'vendor', b'1.0']
    return identifier.encode() + b''.join(struct.pack('<I', len(value)) + value for value in values)


def test_bounded_class_parser_rejects_malformed_and_ambiguous_data():
    header = b'NRSV3L\x01\x00'
    valid = header + struct.pack('<I', 1) + entry()
    assert parse_classes(valid) == [{'class_id':'A'*32, 'name':'Stereo', 'vendor':'vendor', 'version':'1.0'}]
    for bad in (valid[:-1], valid+b'x', header+struct.pack('<I',513),
                header+struct.pack('<I',2)+entry()+entry(),
                header+struct.pack('<I',1)+entry(identifier='g'*32),
                header+struct.pack('<I',1)+entry(name='bad\nname'),
                header+struct.pack('<I',1)+entry(name='')):
        with pytest.raises(Vst3Error): parse_classes(bad)

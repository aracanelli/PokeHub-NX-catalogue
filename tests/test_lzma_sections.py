import lzma

import pytest

from pokehub_catalogue.verify import vcdiff_target_size, CAP


def number(value):
    parts=[value & 127]; value >>= 7
    while value:
        parts.append(128 | (value & 127)); value >>= 7
    return bytes(reversed(parts))


def patch(payload, expanded=512):
    section=number(expanded)+payload
    delta=number(512)+b'\x01'+number(len(section))+b'\x00\x00'+section
    return b'\xd6\xc3\xc4\x00\x01\x02\x00'+number(len(delta))+delta


def test_lzma_vcdiff_checks_decoded_section_size_and_requires_explicit_support():
    compressed=lzma.compress(b'A'*512,check=lzma.CHECK_NONE)
    data=patch(compressed)
    assert vcdiff_target_size(data,allow_lzma=True)==512
    with pytest.raises(ValueError,match='compression'):
        vcdiff_target_size(data)
    for bad in (patch(compressed[:len(compressed)//2]),patch(compressed,513),patch(compressed,CAP+1)):
        with pytest.raises(ValueError):
            vcdiff_target_size(bad,allow_lzma=True)

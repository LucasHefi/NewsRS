import pytest

from newsrs.music_duration import FULL_TEXT_DURATION
from newsrs.yue_worker import YueRequest


@pytest.mark.parametrize("seconds, context", [(120, 4096), (180, 6144), (240, 8192)])
def test_fixed_duration_has_a_matching_context(seconds, context):
    request = YueRequest("První řádek písně", "pop", seconds)
    assert request.engine_duration == seconds
    assert request.engine_sequence == context
    assert request.engine_payload()["duration"] == seconds
    assert "semantic_sampling" not in request.engine_payload()


def test_full_duration_uses_natural_end_with_a_frame_budget():
    request = YueRequest("První řádek písně", "pop", FULL_TEXT_DURATION)
    assert request.engine_duration == 0
    assert request.engine_sequence == 8192
    assert request.engine_payload()["semantic_sampling"] == {"max_tokens": 6000}
    with pytest.raises(ValueError):
        YueRequest("První řádek písně", "pop", FULL_TEXT_DURATION, prevent_early_end=True)

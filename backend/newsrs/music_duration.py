"""Duration choices shared by preset storage, the queue, and the engine."""

MAX_FIXED_DURATION = 240
# The existing duration column stores seconds up to the fixed maximum.
# This extra value keeps all historical numeric durations unambiguous.
FULL_TEXT_DURATION = MAX_FIXED_DURATION + 1
ACE_MAX_DURATION = 120


def duration_supported(model: str, duration: int, prevent_early_end: bool = False) -> bool:
    if model == 'acestep-v15-turbo':
        return 5 <= duration <= ACE_MAX_DURATION and not prevent_early_end
    return 5 <= duration <= MAX_FIXED_DURATION or (duration == FULL_TEXT_DURATION and not prevent_early_end)

import sys

import pytest

from newsrs.windows_pipe_peer import require_pipe_peer


def test_windows_peer_checks_cannot_be_used_on_other_platforms():
    if sys.platform == 'win32':
        pytest.skip('Guard only applies outside Windows')
    with pytest.raises(OSError, match='another platform'):
        require_pipe_peer(1, 1, peer='client')

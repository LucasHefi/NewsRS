from newsrs.windows_yue_process import NarProgress


def test_progress_accepts_only_complete_matching_lines_and_never_regresses():
    progress = NarProgress(4)
    progress.feed(b'private unrelated text\n[NAR] Step 1/4, 10 ms\n[NAR] Step 2/')
    assert progress.value() == 1
    progress.feed(b'4, 20 ms\n[NAR] Step 9/4, bad\n[NAR] Step 1/4, old\n')
    assert progress.value() == 2
    progress.feed(b'[NAR] Step 3/5, wrong total\n' + b'x' * 20000)
    assert progress.value() == 2 and len(progress.pending) <= 1024
    progress.feed(b'[NAR] Step 4/4, hidden in overlong line\n[NAR] Step 4/4, ok\n')
    assert progress.value() == 4

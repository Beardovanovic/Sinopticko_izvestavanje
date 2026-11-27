import pytest


@pytest.fixture(autouse=True)
def _local_index_dir(tmp_path, monkeypatch):
    """Index files of photos and slides (v0.41) go to a test folder, never to the real one."""
    monkeypatch.setenv("SINOPTIK_INDEX_DIR", str(tmp_path / "_indeks"))


@pytest.fixture(autouse=True)
def _no_workplace_role():
    """v0.52: the workplace role of "this PC" is process-wide; every test starts on a PC without a role and
    with no live refresh left over from an earlier test."""
    from sinoptik import workplace
    workplace.set_current(None)
    yield
    workplace.set_current(None)
    try:
        from sinoptik.ui import live as live_ui
    except ImportError:                  # no Qt in this environment
        return
    r = live_ui._shared.pop("refresh", None)
    if r is not None:
        r.timer.stop()

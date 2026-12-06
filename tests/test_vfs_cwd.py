"""Where a VirtualFS keeps its working directory: in memory unless
asked to keep it in the state."""

import pytest

from monkeyfs import VirtualFS


def _fs(**kwargs):
    state: dict = {}
    fs = VirtualFS(state, **kwargs)
    fs.write("/app/main.py", b"print('hi')")
    return fs, state


def test_the_working_directory_is_in_memory_by_default():
    fs, state = _fs()
    fs.chdir("/app")
    assert fs.getcwd() == "/app"
    assert fs.read("main.py") == b"print('hi')"
    assert VirtualFS.CWD_KEY not in state


def test_a_key_the_state_already_holds_is_ignored():
    fs, state = _fs()
    state[VirtualFS.CWD_KEY] = "/app"
    assert fs.getcwd() == "/"
    assert VirtualFS(state).getcwd() == "/"


def test_two_filesystems_over_one_state_have_their_own():
    fs, state = _fs()
    other = VirtualFS(state)
    fs.chdir("/app")
    assert other.getcwd() == "/"


def test_chdir_to_a_missing_directory_still_raises():
    fs, _ = _fs()
    with pytest.raises(FileNotFoundError):
        fs.chdir("/nope")
    assert fs.getcwd() == "/"


def test_persist_cwd_keeps_it_in_the_state_read_live():
    fs, state = _fs(persist_cwd=True)
    fs.chdir("/app")
    assert state[VirtualFS.CWD_KEY] == "/app"
    assert VirtualFS(state, persist_cwd=True).getcwd() == "/app"
    del state[VirtualFS.CWD_KEY]
    assert fs.getcwd() == "/"


def test_the_cwd_key_is_never_a_file():
    fs, state = _fs(persist_cwd=True)
    fs.chdir("/app")
    assert fs.list("/") == ["app"]

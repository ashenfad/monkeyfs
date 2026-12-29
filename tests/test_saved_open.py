"""Standard library modules that keep the ``open()`` they were imported with.

``from builtins import open as _builtin_open`` runs once, so a module
imported before the first ``patch()`` never saw the patched one.
"""

import bz2
import io
import subprocess
import sys
import tarfile
import tokenize

import pytest

from monkeyfs import IsolatedFS, VirtualFS, patch

#: Python 3.10 and 3.11 have the filters only in their later releases.
SAFELY = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}


@pytest.fixture(params=["virtual", "isolated"])
def fs(request, tmp_path):
    if request.param == "virtual":
        return VirtualFS({})
    root = tmp_path / "root"
    root.mkdir()
    return IsolatedFS(str(root))


@pytest.fixture
def host(tmp_path):
    """A host file of each kind, which nothing under ``patch()`` may touch."""
    folder = tmp_path / "host"
    folder.mkdir()
    (folder / "secret.py").write_text("SECRET = 1\n")
    with bz2.open(folder / "t.bz2", "wb") as f:
        f.write(b"secret")
    with tarfile.open(folder / "t.tar", "w") as tar:
        tar.add(folder / "secret.py", "secret.py")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    yield folder
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


def _add(tar, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


@pytest.mark.parametrize("kind", ["", "gz", "bz2", "xz"])
def test_tarfile_uses_the_filesystem(fs, kind):
    with patch(fs):
        with tarfile.open("t.tar", f"w:{kind}") as tar:
            _add(tar, "d/a.txt", b"one")
        with tarfile.open("t.tar") as tar:
            assert tar.getnames() == ["d/a.txt"]
            tar.extractall("out", **SAFELY)
        with open("out/d/a.txt") as f:
            assert f.read() == "one"
    assert fs.exists("t.tar")


def test_tarfile_appends_and_streams(fs):
    with patch(fs):
        with open("a.txt", "w") as f:
            f.write("added")
        with tarfile.open("t.tar", "w") as tar:
            _add(tar, "one", b"1")
        with tarfile.open("t.tar", "a") as tar:
            tar.add("a.txt")
        with tarfile.open("t.tar", "r|") as tar:
            assert [m.name for m in tar] == ["one", "a.txt"]


def test_bz2_uses_the_filesystem(fs):
    with patch(fs):
        with bz2.open("t.bz2", "wt") as f:
            f.write("hello")
        with bz2.open("t.bz2", "rt") as f:
            assert f.read() == "hello"
    assert fs.exists("t.bz2")


def test_tokenize_uses_the_filesystem(fs):
    with patch(fs):
        with open("m.py", "w") as f:
            f.write("x = 1\n")
        with tokenize.open("m.py") as f:
            assert f.read() == "x = 1\n"


@pytest.mark.parametrize("mode", ["r:", "r|", "w", "x", "a", "w|"])
def test_tarfile_leaves_the_host_alone(host, mode):
    # an IsolatedFS under the same temporary folder is a test of its own
    with patch(VirtualFS({})):
        name = "new.tar" if mode == "x" else "t.tar"
        try:
            tarfile.open(f"{host}/{name}", mode).close()
        except OSError:
            return
        assert "r" not in mode, "read a host file"


def test_bz2_and_tokenize_leave_the_host_alone(host):
    with patch(VirtualFS({})):
        with pytest.raises(OSError):
            bz2.open(f"{host}/t.bz2").read()
        with pytest.raises(OSError):
            tokenize.open(f"{host}/secret.py").read()


def test_the_backport_of_tarfile_is_covered():
    """Patches are installed once, so in a process of its own."""
    code = """
import builtins, sys, types
backport = types.ModuleType("backports.tarfile")
backport.bltn_open = builtins.open
sys.modules["backports.tarfile"] = backport
import monkeyfs
with monkeyfs.patch(monkeyfs.VirtualFS({})):
    pass
assert backport.bltn_open is builtins.open
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_the_host_keeps_its_files_outside_patch(host, tmp_path):
    with patch(VirtualFS({})):
        pass
    with tarfile.open(host / "t.tar") as tar:
        assert tar.getnames() == ["secret.py"]
    with bz2.open(tmp_path / "new.bz2", "wb") as f:
        f.write(b"x")
    assert (tmp_path / "new.bz2").exists()


_SCAN = """
import builtins, importlib, io, sys, warnings
warnings.simplefilter("ignore")
real = builtins.open
# these open a browser, print, or need a display
skip = {"antigravity", "this", "idlelib", "tkinter", "turtle", "turtledemo", "test"}
for name in sorted(sys.stdlib_module_names - skip):
    if not name.startswith("_"):
        try:
            importlib.import_module(name)
        except Exception:
            pass  # another platform's
import monkeyfs
with monkeyfs.patch(monkeyfs.VirtualFS({})):
    pass
assert builtins.open is not real and io.open is not real
for name, module in sorted(sys.modules.items()):
    # _io's own is left alone on purpose, and builtins keeps none
    # importing distutils can bring setuptools in, which isn't the subject
    if name == "_io" or name.split(".")[0] not in sys.stdlib_module_names:
        continue
    for attr, value in list(getattr(module, "__dict__", {}).items()):
        if value is real:
            print(f"{name}.{attr}")
        elif isinstance(value, type) and value.__module__ == name:
            for member, held in list(vars(value).items()):
                if held is real or getattr(held, "__func__", None) is real:
                    print(f"{name}.{attr}.{member}")
"""


def test_no_standard_module_keeps_the_real_open():
    """In a process of its own, with all of them imported first. A module a
    new Python adds to these belongs in ``install._SAVED_OPEN``."""
    out = subprocess.run(
        [sys.executable, "-c", _SCAN], capture_output=True, text=True, timeout=120
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == []

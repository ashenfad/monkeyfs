"""Tests for MountFS."""

import errno
import os

import pytest

from monkeyfs import IsolatedFS, VirtualFS, patch
from monkeyfs.mount import MountFS
from monkeyfs.readonly import ReadOnlyFS


def _make_base():
    """Create a VirtualFS with some base files."""
    vfs = VirtualFS({})
    vfs.write("app/main.py", b"print('hi')")
    vfs.write("app/utils.py", b"def add(a,b): return a+b")
    vfs.write("readme.txt", b"hello")
    return vfs


def _make_mount():
    """Create a VirtualFS with some mount files."""
    vfs = VirtualFS({})
    vfs.write("summary.md", b"# Data exploration")
    vfs.write("events/001-prompt.md", b"user: explore")
    vfs.write("events/002-action.md", b"agent: read schema")
    return vfs


class TestMountFSRouting:
    """Operations should route to the correct filesystem."""

    def test_read_from_base(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        assert fs.read("/readme.txt") == b"hello"

    def test_read_from_mount(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        assert fs.read("/chapters/summary.md") == b"# Data exploration"

    def test_read_nested_in_mount(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        assert fs.read("/chapters/events/001-prompt.md") == b"user: explore"

    def test_write_to_base(self):
        base = _make_base()
        fs = MountFS(base, {"/chapters": _make_mount()})
        fs.write("/new.txt", b"new file")
        assert base.read("new.txt") == b"new file"

    def test_write_to_mount(self):
        mount = _make_mount()
        fs = MountFS(_make_base(), {"/chapters": mount})
        fs.write("/chapters/new.md", b"new chapter")
        assert mount.read("new.md") == b"new chapter"

    def test_multiple_mounts(self):
        mount1 = VirtualFS({})
        mount1.write("a.txt", b"mount1")
        mount2 = VirtualFS({})
        mount2.write("b.txt", b"mount2")
        fs = MountFS(_make_base(), {"/m1": mount1, "/m2": mount2})
        assert fs.read("/m1/a.txt") == b"mount1"
        assert fs.read("/m2/b.txt") == b"mount2"

    def test_nested_mounts(self):
        """Deeper mount takes priority over shallower."""
        outer = VirtualFS({})
        outer.write("outer.txt", b"outer")
        inner = VirtualFS({})
        inner.write("inner.txt", b"inner")
        fs = MountFS(_make_base(), {"/a": outer, "/a/b": inner})
        assert fs.read("/a/outer.txt") == b"outer"
        assert fs.read("/a/b/inner.txt") == b"inner"

    def test_mount_and_unmount(self):
        mount = _make_mount()
        fs = MountFS(_make_base())
        # Not mounted yet
        assert not fs.exists("/chapters/summary.md")
        # Mount
        fs.mount("/chapters", mount)
        assert fs.read("/chapters/summary.md") == b"# Data exploration"
        # Unmount
        fs.unmount("/chapters")
        assert not fs.exists("/chapters/summary.md")

    def test_base_unchanged_after_mount_write(self):
        base = _make_base()
        mount = _make_mount()
        fs = MountFS(base, {"/chapters": mount})
        fs.write("/chapters/new.md", b"new")
        assert not base.exists("chapters/new.md")

    def test_cannot_mount_at_root(self):
        with pytest.raises(ValueError, match="Cannot mount"):
            MountFS(_make_base(), {"/": VirtualFS({})})


class TestMountFSDirectoryListing:
    """list() should merge entries from base and mounts."""

    def test_list_root_shows_mount_points(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        entries = fs.list("/")
        assert "chapters" in entries
        assert "app" in entries
        assert "readme.txt" in entries

    def test_list_mount_root(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        entries = fs.list("/chapters")
        assert "summary.md" in entries
        assert "events" in entries

    def test_list_inside_mount(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        entries = fs.list("/chapters/events")
        assert "001-prompt.md" in entries
        assert "002-action.md" in entries

    def test_list_recursive_across_mounts(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        entries = fs.list("/", recursive=True)
        assert "app/main.py" in entries
        assert "chapters/summary.md" in entries
        assert "chapters/events/001-prompt.md" in entries

    def test_list_recursive_within_mount(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        entries = fs.list("/chapters", recursive=True)
        assert "summary.md" in entries
        assert "events/001-prompt.md" in entries

    def test_list_detailed_includes_mounts(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        entries = fs.list_detailed("/")
        names = [e.name for e in entries]
        assert "chapters" in names
        chapter_entry = [e for e in entries if e.name == "chapters"][0]
        assert chapter_entry.is_dir

    def test_list_detailed_uses_real_metadata(self):
        """list_detailed should use actual stat metadata, not synthesized."""
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        entries = fs.list_detailed("/")
        file_entry = [e for e in entries if e.name == "readme.txt"][0]
        assert file_entry.size == 5
        assert not file_entry.is_dir
        assert file_entry.created_at is not None

    def test_isdir_mount_point(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        assert fs.isdir("/chapters")

    def test_isdir_implicit_parent(self):
        """A mount at /a/b makes /a appear as a directory."""
        fs = MountFS(_make_base(), {"/deep/nested": _make_mount()})
        assert fs.isdir("/deep")

    def test_exists_mount_point(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        assert fs.exists("/chapters")

    def test_isfile_mount_point_false(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        assert not fs.isfile("/chapters")


class TestMountFSCwd:
    """CWD should be managed by MountFS, not delegated."""

    def test_default_cwd(self):
        fs = MountFS(_make_base())
        assert fs.getcwd() == "/"

    def test_chdir_in_base(self):
        fs = MountFS(_make_base())
        fs.chdir("/app")
        assert fs.getcwd() == "/app"

    def test_chdir_into_mount(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        fs.chdir("/chapters")
        assert fs.getcwd() == "/chapters"

    def test_relative_path_in_base(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        fs.chdir("/app")
        assert fs.read("main.py") == b"print('hi')"

    def test_relative_path_in_mount(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        fs.chdir("/chapters")
        assert fs.read("summary.md") == b"# Data exploration"

    def test_chdir_nonexistent_raises(self):
        fs = MountFS(_make_base())
        with pytest.raises(FileNotFoundError):
            fs.chdir("/nonexistent")

    def test_chdir_into_implicit_parent(self):
        """Can chdir into implicit parent of a mount."""
        fs = MountFS(_make_base(), {"/deep/nested": _make_mount()})
        fs.chdir("/deep")
        assert fs.getcwd() == "/deep"


class TestMountFSBaseWorkingDirectory:
    """The base is handed absolute paths, so its own working directory
    never changes what a path through the composition names."""

    def _moved_base(self):
        base = _make_base()
        base.chdir("/app")
        return base

    def test_absolute_and_relative_paths_name_the_same_files(self):
        fs = MountFS(self._moved_base(), {"/chapters": _make_mount()})
        assert fs.read("/readme.txt") == b"hello"
        assert fs.read("readme.txt") == b"hello"
        assert sorted(fs.list("/app")) == ["main.py", "utils.py"]
        assert fs.isdir("/app") and not fs.exists("/app/app")

    def test_chdir_and_write_land_where_they_say(self):
        base = self._moved_base()
        fs = MountFS(base, {"/chapters": _make_mount()})
        fs.chdir("/app")
        fs.write("new.py", b"x")
        assert base.read("/app/new.py") == b"x"
        assert not base.exists("/app/app/new.py")
        fs.chdir("/")
        assert fs.read("readme.txt") == b"hello"


class TestMountFSCwdState:
    """``state`` keeps the working directory in a mapping, read live,
    under the key VirtualFS keeps its own under."""

    def test_the_working_directory_is_the_states(self):
        state: dict = {}
        fs = MountFS(_make_base(), state=state)
        assert fs.getcwd() == "/"
        fs.chdir("/app")
        assert state[MountFS.CWD_KEY] == "/app"
        assert fs.read("main.py") == b"print('hi')"

    def test_it_is_read_live(self):
        state: dict = {}
        fs = MountFS(_make_base(), state=state)
        state[MountFS.CWD_KEY] = "/app"
        assert fs.getcwd() == "/app"
        assert fs.read("utils.py") == b"def add(a,b): return a+b"
        del state[MountFS.CWD_KEY]
        assert fs.getcwd() == "/"

    def test_a_base_virtualfs_shares_it(self):
        state: dict = {}
        base = VirtualFS(state, persist_cwd=True)
        base.write("/app/main.py", b"print('hi')")
        fs = MountFS(base, {"/chapters": _make_mount()}, state=state)
        fs.chdir("/app")
        assert MountFS.CWD_KEY == VirtualFS.CWD_KEY
        assert base.getcwd() == "/app"
        assert fs.read("main.py") == base.read("main.py")
        base.chdir("/")
        assert fs.getcwd() == "/"

    def test_a_directory_inside_a_mount_is_kept_by_its_path(self):
        state: dict = {}
        fs = MountFS(_make_base(), {"/chapters": _make_mount()}, state=state)
        fs.chdir("/chapters/events")
        assert state[MountFS.CWD_KEY] == "/chapters/events"
        assert fs.read("001-prompt.md") == b"user: explore"
        assert fs.read("/readme.txt") == b"hello"
        fs.chdir("/chapters")
        assert state[MountFS.CWD_KEY] == "/chapters"

    def test_a_new_composition_on_the_same_state_resumes_there(self):
        state: dict = {}
        mount = _make_mount()
        MountFS(_make_base(), {"/chapters": mount}, state=state).chdir("/chapters")
        again = MountFS(_make_base(), {"/chapters": mount}, state=state)
        assert again.getcwd() == "/chapters"
        assert again.read("summary.md") == b"# Data exploration"

    def test_a_refused_chdir_writes_nothing(self):
        state: dict = {}
        fs = MountFS(_make_base(), state=state)
        with pytest.raises(FileNotFoundError):
            fs.chdir("/nonexistent")
        assert MountFS.CWD_KEY not in state

    def test_under_patch(self):
        state: dict = {}
        fs = MountFS(_make_base(), {"/chapters": _make_mount()}, state=state)
        with patch(fs):
            os.chdir("/chapters")
            assert os.getcwd() == "/chapters"
            with open("summary.md", "rb") as f:
                assert f.read() == b"# Data exploration"
        assert state[MountFS.CWD_KEY] == "/chapters"


class TestMountFSStat:
    """stat() should handle base files, mount files, and mount points."""

    def test_stat_base_file(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        meta = fs.stat("/readme.txt")
        assert meta.size == 5
        assert not meta.is_dir

    def test_stat_mount_file(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        meta = fs.stat("/chapters/summary.md")
        assert meta.size == len(b"# Data exploration")
        assert not meta.is_dir

    def test_stat_mount_point(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        meta = fs.stat("/chapters")
        assert meta.is_dir

    def test_stat_implicit_parent(self):
        fs = MountFS(_make_base(), {"/deep/nested": _make_mount()})
        meta = fs.stat("/deep")
        assert meta.is_dir


class TestMountFSCrossMount:
    """Cross-mount operations should handle correctly."""

    def test_rename_same_mount(self):
        mount = _make_mount()
        fs = MountFS(_make_base(), {"/chapters": mount})
        fs.rename("/chapters/summary.md", "/chapters/overview.md")
        assert fs.read("/chapters/overview.md") == b"# Data exploration"
        assert not fs.exists("/chapters/summary.md")

    def test_rename_cross_mount_file(self):
        """Cross-mount file rename should copy+remove."""
        mount = _make_mount()
        base = _make_base()
        fs = MountFS(base, {"/chapters": mount})
        fs.rename("/chapters/summary.md", "/summary_copy.md")
        assert fs.read("/summary_copy.md") == b"# Data exploration"
        assert not fs.exists("/chapters/summary.md")

    def test_rename_cross_mount_directory_raises(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        with pytest.raises(OSError) as exc_info:
            fs.rename("/chapters/events", "/events_copy")
        assert exc_info.value.errno == errno.EXDEV

    def test_samefile_cross_mount_false(self):
        mount = _make_mount()
        base = VirtualFS({})
        base.write("same.md", b"# Data exploration")
        fs = MountFS(base, {"/chapters": mount})
        assert not fs.samefile("/same.md", "/chapters/summary.md")

    def test_samefile_same_mount(self):
        base = _make_base()
        fs = MountFS(base)
        assert fs.samefile("/readme.txt", "/readme.txt")


class TestMountFSReadOnlyMount:
    """The chapters use case: writable base + read-only mount."""

    def test_readonly_mount_read(self):
        mount = ReadOnlyFS(_make_mount())
        fs = MountFS(_make_base(), {"/chapters": mount})
        assert fs.read("/chapters/summary.md") == b"# Data exploration"

    def test_readonly_mount_write_blocked(self):
        mount = ReadOnlyFS(_make_mount())
        fs = MountFS(_make_base(), {"/chapters": mount})
        with pytest.raises(PermissionError):
            fs.write("/chapters/new.md", b"nope")

    def test_writable_base_with_readonly_mount(self):
        """Base allows writes even when mount is read-only."""
        mount = ReadOnlyFS(_make_mount())
        base = _make_base()
        fs = MountFS(base, {"/chapters": mount})
        fs.write("/new_file.txt", b"works")
        assert fs.read("/new_file.txt") == b"works"


class TestMountFSWithPatch:
    """MountFS should work through the patch() context."""

    def test_patched_open_routes_to_mount(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        with patch(fs):
            with open("/chapters/summary.md", "r") as f:
                assert f.read() == "# Data exploration"

    def test_patched_open_routes_to_base(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        with patch(fs):
            with open("/readme.txt", "r") as f:
                assert f.read() == "hello"

    def test_patched_listdir_merges(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        with patch(fs):
            entries = os.listdir("/")
            assert "chapters" in entries
            assert "app" in entries

    def test_patched_stat_mount_file(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        with patch(fs):
            result = os.stat("/chapters/summary.md")
            assert result.st_size == len(b"# Data exploration")

    def test_patched_readonly_mount_write_blocked(self):
        mount = ReadOnlyFS(_make_mount())
        fs = MountFS(_make_base(), {"/chapters": mount})
        with patch(fs):
            with pytest.raises(PermissionError):
                with open("/chapters/new.md", "w") as f:
                    f.write("nope")


class TestMountFSGlob:
    """glob() should work across mount boundaries."""

    def test_glob_in_base(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        matches = fs.glob("/app/*.py")
        assert "/app/main.py" in matches
        assert "/app/utils.py" in matches

    def test_glob_in_mount(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        matches = fs.glob("/chapters/events/*.md")
        assert "/chapters/events/001-prompt.md" in matches
        assert "/chapters/events/002-action.md" in matches

    def test_glob_mount_root(self):
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        matches = fs.glob("/chapters/*.md")
        assert "/chapters/summary.md" in matches

    def test_glob_relative_with_cwd(self):
        """Relative glob patterns should resolve against MountFS CWD."""
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        fs.chdir("/app")
        matches = fs.glob("*.py")
        assert "/app/main.py" in matches
        assert "/app/utils.py" in matches

    def test_glob_relative_in_mount(self):
        """Relative glob inside a mount should resolve against CWD."""
        fs = MountFS(_make_base(), {"/chapters": _make_mount()})
        fs.chdir("/chapters")
        matches = fs.glob("*.md")
        assert "/chapters/summary.md" in matches

    def test_glob_base_shadowed_by_mount(self):
        """Base FS paths under mount prefixes should not appear in results."""
        base = _make_base()
        # Write a file in base under the mount prefix path
        base.write("chapters/ghost.md", b"should be hidden")
        mount = _make_mount()
        fs = MountFS(base, {"/chapters": mount})
        matches = fs.glob("/chapters/*.md")
        assert "/chapters/summary.md" in matches
        assert "/chapters/ghost.md" not in matches


class TestMountedLinkTargets:
    """A link target read through a mount must name a path in the mount."""

    def test_readlink_prefixes_a_mounted_absolute_target(self, tmp_path):
        """The regression: an IsolatedFS mount reported a host path.

        ``IsolatedFS.symlink()`` stores the host path on disk, so its
        ``readlink()`` used to hand back ``/tmp/.../target.txt``; putting
        the mount prefix on that produced ``/mnt/tmp/.../target.txt``,
        a path nothing could open.
        """
        inner = IsolatedFS(str(tmp_path))
        inner.write("target.txt", b"data")
        inner.symlink("target.txt", "link.txt")
        fs = MountFS(_make_base(), {"/mnt": inner})

        assert fs.readlink("/mnt/link.txt") == "/mnt/target.txt"
        assert fs.read(fs.readlink("/mnt/link.txt")) == b"data"

    def test_readlink_prefixes_a_nested_mounted_target(self, tmp_path):
        inner = IsolatedFS(str(tmp_path))
        inner.write("d/target.txt", b"data")
        inner.symlink("d/target.txt", "d/link.txt")
        fs = MountFS(_make_base(), {"/a/b": inner})

        assert fs.readlink("/a/b/d/link.txt") == "/a/b/d/target.txt"

    def test_readlink_leaves_a_relative_target_alone(self, tmp_path):
        """A relative target resolves against the link's own directory."""
        inner = IsolatedFS(str(tmp_path))
        inner.write("d/target.txt", b"data")
        (tmp_path / "d" / "link.txt").symlink_to("target.txt")
        fs = MountFS(_make_base(), {"/mnt": inner})

        assert fs.readlink("/mnt/d/link.txt") == "target.txt"

    def test_readlink_uses_the_prefix_the_link_routed_through(self, tmp_path):
        """One filesystem mounted twice reads each link from where it was asked."""
        inner = IsolatedFS(str(tmp_path))
        inner.write("target.txt", b"data")
        inner.symlink("target.txt", "link.txt")
        fs = MountFS(_make_base(), {"/one": inner, "/two": inner})

        assert fs.readlink("/one/link.txt") == "/one/target.txt"
        assert fs.readlink("/two/link.txt") == "/two/target.txt"

    def test_readlink_on_the_base_is_not_prefixed(self, tmp_path):
        base = IsolatedFS(str(tmp_path))
        base.write("target.txt", b"data")
        base.symlink("target.txt", "link.txt")
        fs = MountFS(base, {"/mnt": VirtualFS({})})

        assert fs.readlink("/link.txt") == "/target.txt"


class TestComposedMetadataSnapshot:
    """The snapshot reports what the namespace can reach, and nothing else."""

    def test_a_mount_shadows_base_metadata_beneath_it(self):
        """The regression: a shadowed base path stayed in the snapshot.

        Every path operation on ``/data/ghost.txt`` routes to the mount,
        which has no such file, so reporting the base's metadata for it
        described a file nothing could open.
        """
        base = VirtualFS({})
        base.write("app.py", b"x")
        base.write("data/ghost.txt", b"unreachable")
        mount = VirtualFS({})
        mount.write("real.txt", b"hi")
        fs = MountFS(base, {"/data": mount})

        snapshot = fs.get_metadata_snapshot()

        assert "data/ghost.txt" not in snapshot
        assert not fs.exists("/data/ghost.txt")
        assert snapshot["app.py"].size == 1
        assert snapshot["data/real.txt"].size == 2

    def test_the_shadowed_directory_row_goes_too(self):
        """A base directory row at the mount point is shadowed like a file."""
        base = VirtualFS({})
        base.mkdir("data")
        fs = MountFS(base, {"/data": VirtualFS({})})

        assert "data" not in fs.get_metadata_snapshot()

    def test_a_deeper_mount_shadows_a_shallower_one(self):
        outer = VirtualFS({})
        outer.write("keep.txt", b"k")
        outer.write("inner/ghost.txt", b"unreachable")
        inner = VirtualFS({})
        inner.write("real.txt", b"hi")
        fs = MountFS(VirtualFS({}), {"/a": outer, "/a/inner": inner})

        snapshot = fs.get_metadata_snapshot()

        assert "a/inner/ghost.txt" not in snapshot
        assert snapshot["a/keep.txt"].size == 1
        assert snapshot["a/inner/real.txt"].size == 2

    def test_a_mount_root_entry_survives(self):
        mount = VirtualFS({})
        mount.mkdir("sub")
        fs = MountFS(VirtualFS({}), {"/data": mount})

        assert "data/sub" in fs.get_metadata_snapshot()

    def test_every_reported_path_routes_to_the_filesystem_that_reported_it(self):
        base = VirtualFS({})
        base.write("app.py", b"x")
        base.write("data/ghost.txt", b"unreachable")
        mount = VirtualFS({})
        mount.write("real.txt", b"hi")
        fs = MountFS(base, {"/data": mount})

        for path, meta in fs.get_metadata_snapshot().items():
            assert fs.exists("/" + path), f"{path} is reported but unreachable"
            assert fs.stat("/" + path).size == meta.size


class TestNestedMountListing:
    """A recursive listing shows what a read at each path would serve,
    however deeply the mounts nest."""

    @staticmethod
    def _nested():
        base = VirtualFS()
        base.write("base.txt", b"b")
        base.write("workspace/data/shadowed.txt", b"gone")
        data = VirtualFS()
        data.write("d.txt", b"d")
        data.write("out/inner-shadowed.txt", b"gone")
        out = VirtualFS()
        out.write("o.txt", b"o")
        return MountFS(base, {"/workspace/data": data, "/workspace/data/out": out})

    def test_root_walks_into_every_nested_mount(self):
        fs = self._nested()
        assert fs.list("/", recursive=True) == [
            "base.txt",
            "workspace",
            "workspace/data",
            "workspace/data/d.txt",
            "workspace/data/out",
            "workspace/data/out/o.txt",
        ]

    def test_an_implicit_parent_walks_into_the_mounts_below_it(self):
        fs = self._nested()
        assert fs.list("/workspace", recursive=True) == [
            "data",
            "data/d.txt",
            "data/out",
            "data/out/o.txt",
        ]

    def test_a_mount_walks_into_the_mount_nested_in_it(self):
        fs = self._nested()
        assert fs.list("/workspace/data", recursive=True) == [
            "d.txt",
            "out",
            "out/o.txt",
        ]

    def test_a_deeper_mount_shadows_what_lies_beneath_it(self):
        fs = self._nested()
        listed = fs.list("/", recursive=True)
        assert "workspace/data/shadowed.txt" not in listed
        assert "workspace/data/out/inner-shadowed.txt" not in listed
        # what the listing names is what a read serves
        for name in listed:
            if not fs.isdir("/" + name):
                assert fs.read("/" + name)

    def test_a_flat_listing_still_names_only_the_next_component(self):
        fs = self._nested()
        assert fs.list("/") == ["base.txt", "workspace"]
        assert fs.list("/workspace") == ["data"]
        assert fs.list("/workspace/data") == ["d.txt", "out"]

    def test_list_detailed_covers_the_nested_mount(self):
        fs = self._nested()
        paths = [e.path for e in fs.list_detailed("/", recursive=True)]
        assert "/workspace/data/out/o.txt" in paths

    def test_list_detailed_over_an_isolated_mount_stays_in_the_namespace(
        self, tmp_path
    ):
        """The mount prefix goes on once, and the sandbox root never appears."""
        inner = IsolatedFS(str(tmp_path))
        inner.write("sub/one.txt", b"x")
        fs = MountFS(VirtualFS({}), {"/data": inner})
        fs.write("/top.txt", b"t")

        assert [e.path for e in fs.list_detailed("/")] == ["/data", "/top.txt"]
        assert [e.path for e in fs.list_detailed("/data", recursive=True)] == [
            "/data/sub",
            "/data/sub/one.txt",
        ]
        for entry in fs.list_detailed("/", recursive=True):
            assert not entry.path.startswith("//")
            assert str(tmp_path) not in entry.path
            if not entry.is_dir:
                assert fs.read(entry.path)

        fs.chdir("/data")
        assert [e.path for e in fs.list_detailed("sub")] == ["sub/one.txt"]

    def test_an_implicit_parent_inside_a_mount_lists_like_one_in_the_base(self):
        outer = VirtualFS()
        deep = VirtualFS()
        deep.write("leaf.txt", b"x")
        fs = MountFS(VirtualFS(), {"/a": outer, "/a/missing/deep": deep})
        assert fs.exists("/a/missing") and fs.isdir("/a/missing")
        assert fs.list("/a/missing") == ["deep"]
        assert fs.list("/a/missing", recursive=True) == ["deep", "deep/leaf.txt"]
        assert fs.list("/a", recursive=True) == [
            "missing",
            "missing/deep",
            "missing/deep/leaf.txt",
        ]


class TestImpliedDirectories:
    """A directory the composition shows on the way to a mount takes
    creates, whether or not the filesystem owning its path holds it."""

    @staticmethod
    def _composed(mounts=("/workspace/docs",), base=None):
        base = VirtualFS() if base is None else base
        docs = VirtualFS()
        docs.write("README.md", b"reference")
        return base, MountFS(base, {m: ReadOnlyFS(docs) for m in mounts})

    def test_open_for_write_in_an_implied_directory(self):
        base, fs = self._composed()
        assert fs.isdir("/workspace") and not base.isdir("workspace")
        with fs.open("/workspace/a.txt", "w") as f:
            f.write("x")
        assert base.isdir("workspace")
        assert base.read("workspace/a.txt") == b"x"

    def test_patched_open_in_an_implied_directory(self):
        base, fs = self._composed()
        with patch(fs):
            with open("/workspace/a.txt", "w") as f:
                f.write("x")
            with open("/workspace/b.bin", "xb") as f:
                f.write(b"y")
            with open("/workspace/c.txt", "a") as f:
                f.write("z")
        assert base.read("workspace/a.txt") == b"x"
        assert base.read("workspace/b.bin") == b"y"
        assert base.read("workspace/c.txt") == b"z"

    def test_write_mkdir_and_rename_into_an_implied_directory(self):
        base, fs = self._composed()
        fs.mkdir("/workspace/sub")
        assert base.isdir("workspace/sub")

        base2, fs2 = self._composed()
        fs2.write("/workspace/w.txt", b"w")
        assert base2.read("workspace/w.txt") == b"w"

        base3, fs3 = self._composed()
        fs3.write("/top.txt", b"t")
        fs3.rename("/top.txt", "/workspace/moved.txt")
        assert base3.read("workspace/moved.txt") == b"t"

    def test_every_implied_level_takes_a_create(self):
        base, fs = self._composed(mounts=("/workspace/inputs/docs",))
        fs.write("/workspace/a.txt", b"a")
        with fs.open("/workspace/inputs/b.txt", "w") as f:
            f.write("b")
        assert base.read("workspace/a.txt") == b"a"
        assert base.read("workspace/inputs/b.txt") == b"b"

    def test_an_implied_directory_inside_a_mount(self):
        outer = VirtualFS()
        deep = VirtualFS()
        deep.write("leaf.txt", b"x")
        fs = MountFS(VirtualFS(), {"/a": outer, "/a/missing/deep": deep})
        with fs.open("/a/missing/new.txt", "w") as f:
            f.write("n")
        assert outer.read("missing/new.txt") == b"n"

    def test_a_missing_directory_leading_to_no_mount_stays_missing(self):
        base, fs = self._composed()
        with pytest.raises(FileNotFoundError):
            fs.open("/workspace/new/b.txt", "w")
        assert not base.exists("workspace/new")

    def test_a_read_leaves_the_base_alone(self):
        base, fs = self._composed()
        with pytest.raises(FileNotFoundError):
            fs.open("/workspace/a.txt", "r")
        assert fs.access("/workspace", os.W_OK)
        assert not base.exists("workspace")

    def test_access_answers_for_where_a_create_lands(self):
        _, fs = self._composed(mounts=("/workspace/inputs/docs",))
        for path in ("/workspace", "/workspace/inputs"):
            assert fs.access(path, os.F_OK)
            assert fs.access(path, os.W_OK)
        assert not fs.access("/workspace/inputs/docs", os.W_OK)

    def test_a_read_only_base_refuses_the_create(self):
        _, fs = self._composed(base=ReadOnlyFS(VirtualFS()))
        assert not fs.access("/workspace", os.W_OK)
        with pytest.raises(PermissionError):
            fs.open("/workspace/a.txt", "w")

    def test_an_isolated_base_gets_a_real_directory(self, tmp_path):
        base, fs = self._composed(base=IsolatedFS(str(tmp_path)))
        with fs.open("/workspace/a.txt", "w") as f:
            f.write("x")
        assert (tmp_path / "workspace" / "a.txt").read_text() == "x"

    def test_a_failed_rename_leaves_the_base_as_it_was(self):
        base, fs = self._composed()
        with pytest.raises(FileNotFoundError):
            fs.rename("/missing", "/workspace/new")
        assert not base.exists("workspace")

    def test_a_refused_cross_mount_rename_leaves_the_base_as_it_was(self):
        base = VirtualFS()
        outer = VirtualFS()
        outer.makedirs("tree")
        fs = MountFS(
            base, {"/outer": outer, "/workspace/docs": ReadOnlyFS(VirtualFS())}
        )
        with pytest.raises(OSError) as raised:
            fs.rename("/outer/tree", "/workspace/tree")
        assert raised.value.errno == errno.EXDEV
        assert not base.exists("workspace")

    def test_an_invalid_open_mode_leaves_the_base_as_it_was(self, tmp_path):
        _, fs = self._composed(base=IsolatedFS(str(tmp_path)))
        with pytest.raises(ValueError):
            fs.open("/workspace/a.txt", "wq")
        assert not (tmp_path / "workspace").exists()

    def test_every_level_made_for_a_failed_create_is_removed(self):
        base, fs = self._composed(mounts=("/workspace/inputs/docs",))
        with pytest.raises(FileNotFoundError):
            fs.rename("/missing", "/workspace/inputs/new")
        assert not base.exists("workspace")

    def test_a_directory_something_landed_in_stays(self):
        class Partial(VirtualFS):
            def write_many(self, files):
                first, *_ = files
                self.write(first, files[first])
                raise OSError(errno.ENOSPC, "full")

        base = Partial()
        fs = MountFS(base, {"/workspace/docs": ReadOnlyFS(VirtualFS())})
        with pytest.raises(OSError):
            fs.write_many({"/workspace/a.txt": b"a", "/workspace/b.txt": b"b"})
        assert base.read("workspace/a.txt") == b"a"

    def test_a_directory_the_base_already_held_is_never_removed(self):
        base, fs = self._composed()
        base.makedirs("workspace")
        with pytest.raises(FileNotFoundError):
            fs.rename("/missing", "/workspace/new")
        assert base.isdir("workspace")

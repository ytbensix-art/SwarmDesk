"""Disposable Git worktrees, merge conflicts and rollback checks."""
import os

import pytest

from swarm.storage import Store
from swarm.workspace import Backups, Branch, files, git, stamp


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "Тестовый репозиторий"
    root.mkdir()
    git(root, "init")
    git(root, "config", "user.name", "QA")
    git(root, "config", "user.email", "qa@example.invalid")
    git(root, "config", "commit.gpgSign", "false")
    git(root, "config", "core.autocrlf", "false")
    (root / "common.txt").write_bytes(b"initial\n")
    git(root, "add", "common.txt")
    git(root, "commit", "-m", "baseline")
    return root


def test_branch_parallel_and_separate_index(repo, tmp_path):
    tracked = repo / "common.txt"
    tracked.write_bytes(b"staged\n")
    git(repo, "add", "common.txt")
    tracked.write_bytes(b"unstaged\n")
    (repo / "untracked.txt").write_bytes(b"untracked\n")
    index = git(repo, "write-tree")
    a, b = [Branch(repo, tmp_path / f"agent-{k}") for k in ("a", "b")]
    for branch in (a, b):
        other = branch.open()
        assert other == branch.open()
        assert (other / "common.txt").read_bytes() == b"unstaged\n"
        assert (other / "untracked.txt").read_bytes() == b"untracked\n"
    (a.folder / "one.txt").write_bytes(b"from first")
    (b.folder / "two.bin").write_bytes(bytes(range(256)))
    assert not (repo / "one.txt").exists()
    assert not (b.folder / "one.txt").exists()
    assert "one.txt" in a.merge()
    assert "two.bin" in b.merge()
    assert (repo / "one.txt").read_bytes() == b"from first"
    assert (repo / "two.bin").read_bytes() == bytes(range(256))
    assert tracked.read_bytes() == b"unstaged\n"
    assert git(repo, "write-tree") == index
    assert not a.folder.exists() and not b.folder.exists()


def test_branch_conflict_preserves_user_and_agent(repo, tmp_path):
    branch = Branch(repo, tmp_path / "worktree")
    worktree = branch.open()
    (repo / "common.txt").write_bytes(b"user\n")
    (worktree / "common.txt").write_bytes(b"agent\n")
    with pytest.raises(ValueError, match="conflict"):
        branch.merge()
    assert (repo / "common.txt").read_bytes() == b"user\n"
    assert (worktree / "common.txt").read_bytes() == b"agent\n"


def test_files_and_schedule_conditions(repo):
    assert stamp(repo, "git:dirty") is False
    assert stamp(repo, "exists:common.txt") is True
    assert stamp(repo, "exists:marker") is False
    before = stamp(repo, "changed:marker")
    (repo / "marker").write_bytes(b"\x00\x01\x03")
    assert before != stamp(repo, "changed:marker")
    assert stamp(repo, "git:dirty") is True
    with pytest.raises(ValueError, match="Binary"):
        files(repo, "marker")
    for condition in ("exists:../", "changed:../", "invalid"):
        with pytest.raises(ValueError):
            stamp(repo, condition)


@pytest.mark.asyncio
async def test_checkpoint_rotation_bytes_and_extra_files(tmp_path):
    db = Store(tmp_path / "home")
    try:
        root = tmp_path / "project"
        root.mkdir()
        p = db.put("projects", path=str(root))
        service = Backups(db)
        f = root / "blob.bin"
        f.write_bytes(os.urandom(2048))
        db.save_settings({"max_bytes": 3100})
        a = await service.create(p)
        b = await service.create(p)
        assert db.where("backups") == [b]
        assert not (service.dir / (a["id"] + ".zip")).exists()
        db.save_settings({"max_bytes": 500})
        with pytest.raises(ValueError):
            await service.create(p)
        assert len(list(service.dir.glob("*.zip"))) == 1
        db.save_settings({"max_bytes": 100000})
        before = f.read_bytes()
        f.write_bytes(b"new")
        extra = root / "extra.txt"
        extra.write_text("user")
        await service.restore(b["id"])
        assert f.read_bytes() == before
        assert extra.read_text() == "user"
        rollback = db.where("backups", reason="restore")[0]
        await service.restore(rollback["id"])
        assert f.read_bytes() == b"new"
        db.save_settings({"backups": False})
        assert await service.create(p, "periodic") is None
    finally:
        db.conn.close()

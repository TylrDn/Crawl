import hashlib

import pytest

from crawl.blobs import BlobCorrupt, LocalDiskBlobStore


def test_round_trip_is_addressed_by_sha256(tmp_path):
    store = LocalDiskBlobStore(tmp_path)
    digest = store.put(b"hello")
    assert digest == hashlib.sha256(b"hello").hexdigest()
    assert store.get(digest) == b"hello" and store.has(digest)


def test_duplicate_bytes_share_one_file(tmp_path):
    store = LocalDiskBlobStore(tmp_path)
    assert store.put(b"same") == store.put(b"same")
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert len(files) == 1


def test_missing_blob_raises_key_error(tmp_path):
    store = LocalDiskBlobStore(tmp_path)
    assert not store.has("0" * 64)
    with pytest.raises(KeyError):
        store.get("0" * 64)


def test_corrupted_blob_is_detected_on_read(tmp_path):
    store = LocalDiskBlobStore(tmp_path)
    digest = store.put(b"original")
    next(p for p in tmp_path.rglob("*") if p.is_file()).write_bytes(b"tampered")
    with pytest.raises(BlobCorrupt):
        store.get(digest)


@pytest.mark.parametrize("bad", ["../../etc/passwd", "ABC", "g" * 64, ""])
def test_rejects_keys_that_are_not_sha256_hex(tmp_path, bad):
    store = LocalDiskBlobStore(tmp_path)
    with pytest.raises(ValueError):
        store.get(bad)


def test_interrupted_write_leaves_no_partial_blob(tmp_path, monkeypatch):
    store = LocalDiskBlobStore(tmp_path)

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", fail)
    with pytest.raises(OSError):
        store.put(b"data")
    monkeypatch.undo()
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]
    assert store.get(store.put(b"data")) == b"data"

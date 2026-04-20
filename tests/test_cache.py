import os, io
import pytest
from ..mincomp.core.cache import cacheStore, cacheLoad, CacheLoadError, CacheStoreError


def roundtrip(obj, tmp_path):
    path = tmp_path / "data.bin"
    cacheStore(obj, path)
    return cacheLoad(path)


def test_basic_types(tmp_path):
    data = [1, 2.5, "hello", b"\x00\x01"]
    assert roundtrip(data, tmp_path) == data


def test_nested_structures(tmp_path):
    data = {
        "a": [1, 2, ("x", b"y")],
        "b": {"nested": ("z", 3.14)},
    }
    assert roundtrip(data, tmp_path) == data


def test_string_and_bytes_dedup(tmp_path):
    shared_str = "apple"
    shared_bytes = b"\x01\x02"

    data = [
        shared_str,
        shared_str,
        (shared_str, shared_bytes),
        {"k": shared_str, "v": shared_bytes},
    ]

    result = roundtrip(data, tmp_path)
    assert result == data


def test_empty_structures(tmp_path):
    data = {"a": [], "b": {}, "c": (), "d": ""}
    assert roundtrip(data, tmp_path) == data


def test_large_numbers(tmp_path):
    data = [2**60, -2**60, 1.79e308, -1.79e308]
    assert roundtrip(data, tmp_path) == data


def test_invalid_type_store(tmp_path):
    class Bad:
        pass

    path = tmp_path / "bad.bin"
    with pytest.raises((CacheStoreError)):
        cacheStore(Bad(), path)


def test_invalid_magic(tmp_path):
    path = tmp_path / "corrupt.bin"

    # write invalid file
    with open(path, "wb") as f:
        f.write(b"XXXX")

    with pytest.raises((CacheLoadError)):
        cacheLoad(path)


def test_truncated_file(tmp_path):
    path = tmp_path / "trunc.bin"

    cacheStore([1, 2, 3], path)

    # truncate file
    with open(path, "rb") as f:
        data = f.read()[:5]

    with open(path, "wb") as f:
        f.write(data)

    with pytest.raises(Exception):
        cacheLoad(path)


def test_fileobj_roundtrip():
    buf = io.BytesIO()
    data = {"x": ("apple", b"\x01")}

    cacheStore(data, fileobj=buf)

    buf.seek(0)
    result = cacheLoad(fileobj=buf)

    assert result == data


def test_fileobj_invalid():
    class Bad:
        pass

    with pytest.raises(Exception):
        cacheStore({"a": 1}, fileobj=Bad())


def test_mutual_exclusion(tmp_path):
    path = tmp_path / "x.bin"

    with pytest.raises(Exception):
        cacheStore({"a": 1}, path=path, fileobj=object())

    with pytest.raises(Exception):
        cacheLoad(path=path, fileobj=object())
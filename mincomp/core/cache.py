from io import BufferedReader, BufferedWriter
import struct
from typing import Any, BinaryIO
__all__ = [
    'CacheStoreError',
    'cacheStore',
    'CacheLoadError',
    'cacheLoad',
]

# ----------------------------
# Errors
# ----------------------------

class CacheStoreError(Exception): pass
class CacheLoadError(Exception): pass

# ----------------------------
# Type Tags
# ----------------------------

TYPE_INT = 0
TYPE_FLOAT = 1
TYPE_STR = 2
TYPE_TUPLE = 3
TYPE_LIST = 4
TYPE_DICT = 5
TYPE_BYTES = 6

MAGIC = b"BTBL"
VERSION = 1

# ----------------------------
# STORE
# ----------------------------

def cacheStore(obj: Any, path: str | None = None, fileobj=None):
    if (path is None) == (fileobj is None):
        raise CacheStoreError("Provide exactly one of path or fileobj")
    if fileobj is not None:
        try: assert fileobj.writable()
        except BaseException: raise CacheStoreError("Provided fileobj has no 'writable' attribute, or is not writable")
        if not (hasattr(fileobj, 'write') and callable(fileobj.write)):
            raise CacheStoreError("Provided fileobj has no 'write' attribute, or attribute is not callable")

    str_table = {}
    str_list = []

    bytes_table = {}
    bytes_list = []

    # ---- collect unique strings and bytes ----
    def collect(o):
        if isinstance(o, str):
            if o not in str_table:
                str_table[o] = len(str_list)
                str_list.append(o)

        elif isinstance(o, bytes):
            if o not in bytes_table:
                bytes_table[o] = len(bytes_list)
                bytes_list.append(o)

        elif isinstance(o, (list, tuple)):
            for x in o:
                collect(x)

        elif isinstance(o, dict):
            for k, v in o.items():
                collect(k)
                collect(v)

        elif isinstance(o, (int, float)):
            pass

        else:
            raise CacheStoreError(f"Unsupported type: {type(o)}")

    collect(obj)

    def writeFile(f: BufferedWriter):
        # ---- header ----
        f.write(MAGIC)
        f.write(struct.pack("<I", VERSION))

        # ---- string table ----
        f.write(struct.pack("<I", len(str_list)))
        for s in str_list:
            data = s.encode("utf-8")
            f.write(struct.pack("<I", len(data)))
            f.write(data)

        # ---- bytes table ----
        f.write(struct.pack("<I", len(bytes_list)))
        for b in bytes_list:
            f.write(struct.pack("<I", len(b)))
            f.write(b)

        # ---- main object ----
        _write_obj(f, obj, str_table, bytes_table)

    if path is not None:
        with open(path, "wb") as f: writeFile(f)
    else:
        writeFile(fileobj)


def _write_obj(f: BinaryIO, obj: Any, str_table, bytes_table):
    if isinstance(obj, int):
        f.write(struct.pack("<Bq", TYPE_INT, obj))

    elif isinstance(obj, float):
        f.write(struct.pack("<Bd", TYPE_FLOAT, obj))

    elif isinstance(obj, str):
        idx = str_table[obj]
        f.write(struct.pack("<BI", TYPE_STR, idx))

    elif isinstance(obj, bytes):
        idx = bytes_table[obj]
        f.write(struct.pack("<BI", TYPE_BYTES, idx))

    elif isinstance(obj, tuple):
        f.write(struct.pack("<BI", TYPE_TUPLE, len(obj)))
        for item in obj:
            _write_obj(f, item, str_table, bytes_table)

    elif isinstance(obj, list):
        f.write(struct.pack("<BI", TYPE_LIST, len(obj)))
        for item in obj:
            _write_obj(f, item, str_table, bytes_table)

    elif isinstance(obj, dict):
        # Optional: deterministic ordering
        items = obj.items()
        # items = sorted(obj.items(), key=lambda kv: str(kv[0]))

        f.write(struct.pack("<BI", TYPE_DICT, len(obj)))
        for k, v in items:
            _write_obj(f, k, str_table, bytes_table)
            _write_obj(f, v, str_table, bytes_table)

    else:
        raise CacheStoreError(f"Unsupported type: {type(obj)}")


# ----------------------------
# LOAD
# ----------------------------

def cacheLoad(path: str | None = None, fileobj=None) -> Any:
    if (path is None) == (fileobj is None):
        raise CacheLoadError("Provide exactly one of path or fileobj")
    if fileobj is not None:
        try: assert fileobj.readable()
        except BaseException: raise CacheStoreError("Provided fileobj has no 'readable' attribute, or is not readable")
        if not (hasattr(fileobj, 'read') and callable(fileobj.read)):
            raise CacheStoreError("Provided fileobj has no 'read' attribute, or attribute is not callable")

    def readFile(f: BufferedReader):
        # ---- header ----
        magic = f.read(4)
        if magic != MAGIC:
            raise CacheLoadError("Invalid file format")

        version = struct.unpack("<I", f.read(4))[0]
        if version != VERSION:
            raise CacheLoadError(f"Unsupported version: {version}")

        # ---- string table ----
        n_strings = struct.unpack("<I", f.read(4))[0]
        str_list = []
        for _ in range(n_strings):
            length = struct.unpack("<I", f.read(4))[0]
            s = f.read(length).decode("utf-8")
            str_list.append(s)

        # ---- bytes table ----
        n_bytes = struct.unpack("<I", f.read(4))[0]
        bytes_list = []
        for _ in range(n_bytes):
            length = struct.unpack("<I", f.read(4))[0]
            b = f.read(length)
            bytes_list.append(b)

        # ---- main object ----
        return _read_obj(f, str_list, bytes_list)

    if path is not None:
        with open(path, "rb") as f: return readFile(f)
    else: return readFile(fileobj)


def _read_obj(f: BinaryIO, str_list, bytes_list):
    (t,) = struct.unpack("<B", f.read(1))

    if t == TYPE_INT:
        (value,) = struct.unpack("<q", f.read(8))
        return value

    elif t == TYPE_FLOAT:
        (value,) = struct.unpack("<d", f.read(8))
        return value

    elif t == TYPE_STR:
        (idx,) = struct.unpack("<I", f.read(4))
        return str_list[idx]

    elif t == TYPE_BYTES:
        (idx,) = struct.unpack("<I", f.read(4))
        return bytes_list[idx]

    elif t == TYPE_TUPLE:
        (length,) = struct.unpack("<I", f.read(4))
        return tuple(_read_obj(f, str_list, bytes_list) for _ in range(length))

    elif t == TYPE_LIST:
        (length,) = struct.unpack("<I", f.read(4))
        return [_read_obj(f, str_list, bytes_list) for _ in range(length)]

    elif t == TYPE_DICT:
        (length,) = struct.unpack("<I", f.read(4))
        d = {}
        for _ in range(length):
            k = _read_obj(f, str_list, bytes_list)
            v = _read_obj(f, str_list, bytes_list)
            d[k] = v
        return d

    else:
        raise CacheLoadError(f"Unknown type tag: {t}")
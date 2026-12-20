"""Fast JSON serialization/deserialization with optional ``orjson`` / ``msgspec`` acceleration.

Uses ``orjson.dumps`` (when installed) for fast UTF-8 JSON encoding and
``msgspec.json.decode`` (when installed) for low-memory large-payload decoding,
falling back transparently to the Python standard library ``json`` module.
"""

from __future__ import annotations

import contextlib
import json
from typing import Any

__all__ = ["dumps_bytes", "loads_bytes"]

_orjson: Any = None
_msgspec_json: Any = None

with contextlib.suppress(ImportError):
    import orjson as _orjson_mod  # type: ignore[import-not-found]

    _orjson = _orjson_mod

with contextlib.suppress(ImportError):
    import msgspec.json as _msgspec_json_mod  # type: ignore[import-not-found]

    _msgspec_json = _msgspec_json_mod


def dumps_bytes(obj: Any) -> bytes:
    """Serialize ``obj`` to UTF-8 JSON bytes."""
    if _orjson is not None:
        return bytes(_orjson.dumps(obj, default=str))
    if _msgspec_json is not None:
        return bytes(_msgspec_json.encode(obj, enc_hook=str))
    return json.dumps(obj, default=str, ensure_ascii=False).encode("utf-8")


def loads_bytes(raw: bytes | bytearray | memoryview) -> Any:
    """Deserialize UTF-8 JSON bytes into Python objects."""
    if _msgspec_json is not None:
        return _msgspec_json.decode(raw)
    if _orjson is not None:
        return _orjson.loads(raw)
    return json.loads(bytes(raw).decode("utf-8"))

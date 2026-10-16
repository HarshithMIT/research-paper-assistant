"""Packed local float32 vectors; no remote vector store holds private text."""

import math
import struct


def pack_vector(values: list[float], dimensions: int) -> bytes:
    if len(values) != dimensions or any(not math.isfinite(x) for x in values):
        raise ValueError("Invalid embedding vector")
    return struct.pack(f"<{dimensions}f", *values)


def unpack_vector(value: bytes, dimensions: int) -> tuple[float, ...]:
    if len(value) != dimensions * 4:
        raise ValueError("Invalid stored embedding vector")
    return struct.unpack(f"<{dimensions}f", value)

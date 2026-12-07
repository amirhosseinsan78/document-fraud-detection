"""Bounded local visualization cache. Not a substitute for raw inference evidence."""

import hashlib
import zlib

import numpy as np

from euroid_forensics.image_processing.loading import MAX_PIXELS


def pack_map(values, shape):
    values = np.asarray(values)
    if (
        values.shape != shape
        or values.size > MAX_PIXELS
        or not np.isfinite(values).all()
        or values.min() < 0
        or values.max() > 1
    ):
        raise ValueError("Invalid visualization map.")
    raw = np.rint(values * 255).astype(np.uint8).tobytes()
    return zlib.compress(raw), hashlib.sha256(raw).hexdigest()


def unpack_map(blob, digest, shape):
    height, width = shape
    size = height * width
    if not 0 < size <= MAX_PIXELS or not isinstance(blob, bytes) or len(blob) > size + 65536:
        raise ValueError("Invalid cached map size.")
    decoder = zlib.decompressobj()
    raw = decoder.decompress(blob, size + 1)
    if len(raw) != size or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError("Invalid cached map payload.")
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Cached map checksum mismatch.")
    return np.frombuffer(raw, dtype=np.uint8).reshape(shape).astype(np.float32) / 255

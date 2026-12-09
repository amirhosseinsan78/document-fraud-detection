"""Bounded PNG container health checks, independent of image authenticity."""

import struct
import zlib

from euroid_forensics.image_processing.loading import MAX_BYTES

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_CHECK = "PNG container integrity"
_MAX_CHUNKS = 100_000


def inspect_png_container(data: bytes) -> tuple[str, str, str]:
    """Check the basic chunk envelope and checksums without decoding pixels."""

    def review(message):
        return PNG_CHECK, "Review", message

    if len(data) > MAX_BYTES or not data.startswith(PNG_SIGNATURE):
        return review("PNG container could not be inspected within the supported file limits.")

    view = memoryview(data)
    offset = len(PNG_SIGNATURE)
    count = 0
    has_data = False
    data_ended = False
    while offset < len(view):
        count += 1
        if count > _MAX_CHUNKS:
            return review("PNG structural inspection exceeded its bounded work limit.")
        if len(view) - offset < 12:
            return review("PNG container is incomplete.")
        length, kind = struct.unpack_from(">I4s", view, offset)
        end = offset + 12 + length
        if length > 0x7FFFFFFF or end > len(view):
            return review("PNG container has an invalid or incomplete chunk envelope.")
        if not all(65 <= c <= 90 or 97 <= c <= 122 for c in kind):
            return review("PNG container has an invalid chunk identifier.")
        if (count == 1 and (kind != b"IHDR" or length != 13)) or (count > 1 and kind == b"IHDR"):
            return review("PNG container has an invalid header structure.")
        recorded_crc = struct.unpack_from(">I", view, end - 4)[0]
        if zlib.crc32(view[offset + 4 : end - 4]) != recorded_crc:
            return review("PNG container checksum validation failed.")
        if kind == b"IDAT":
            if data_ended:
                return review("PNG image-data chunk ordering is inconsistent.")
            has_data = True
        elif has_data:
            data_ended = True
        if kind == b"IEND":
            if length or not has_data or end != len(view):
                return review("PNG container termination is inconsistent.")
            return (
                PNG_CHECK,
                "Readable",
                "Basic chunk envelope, checksums and termination verified. "
                "Container health only; not proof of authenticity.",
            )
        offset = end
    return review("PNG container is incomplete.")

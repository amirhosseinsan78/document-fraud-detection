"""Isolated OCR entry point so a timed-out native engine can be stopped."""

import io
import sys

from PIL import Image


def main():
    from tesserocr import OEM, PSM, PyTessBaseAPI, tesseract_version

    with Image.open(io.BytesIO(sys.stdin.buffer.read())) as image:
        with PyTessBaseAPI(
            path=sys.argv[1],
            lang="ind",
            psm=int(sys.argv[2]) if len(sys.argv) > 2 else PSM.SINGLE_BLOCK,
            oem=OEM.LSTM_ONLY,
        ) as api:
            api.SetImage(image)
            sys.stdout.buffer.write(
                (tesseract_version().splitlines()[0] + "\n" + api.GetTSVText(0)).encode("utf-8")
            )


if __name__ == "__main__":
    main()

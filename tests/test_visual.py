import io

import numpy as np
import pytest
from PIL import Image, ImageDraw

from euroid_forensics.document_validation.visual import (
    describe_geometry,
    inspect_geometry,
    validate_boundary,
)
from euroid_forensics.domain.evidence import aggregate_evidence
from euroid_forensics.image_processing.loading import decode_image


def photo(rectangle=True):
    image = Image.new("RGB", (640, 480), "white")
    if rectangle:
        ImageDraw.Draw(image).rectangle((100, 100, 540, 380), fill="black")
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return decode_image(stream.getvalue(), "test.png")


def test_geometry_candidate_and_original_preservation():
    asset = photo()
    before = asset.bgr.copy()
    report = inspect_geometry(asset)
    status, _, points = describe_geometry(report, asset.sha256, asset.width, asset.height)
    assert status == "Candidate only"
    assert len(points) == 4
    np.testing.assert_array_equal(asset.bgr, before)
    assert describe_geometry(report, "wrong")[0] == "Not available"
    assert describe_geometry(report, asset.sha256, width=100)[0] == "Not available"
    assert describe_geometry({**report, "version": 2}, asset.sha256)[0] == "Not available"
    rows = aggregate_evidence(
        source_sha256=asset.sha256,
        photo_verified=True,
        visual_report=report,
        image_width=asset.width,
        image_height=asset.height,
    )
    assert next(r for r in rows if r.section == "Visual validation").status == "Candidate only"
    rows = aggregate_evidence(
        source_sha256=asset.sha256, photo_verified=False, visual_report=report
    )
    assert next(r for r in rows if r.section == "Visual validation").status == "Not available"


def test_no_candidate_is_not_fraud():
    asset = photo(False)
    report = inspect_geometry(asset)
    assert report["boundary"] == []
    assert describe_geometry(report, asset.sha256)[0] == "No candidate"


@pytest.mark.parametrize(
    "points",
    [
        None,
        [[-1, 10], [20, 10], [20, 20], [10, 20]],
        [[10, 10], [10, 10], [20, 20], [10, 20]],
        [[10, 10], [20, 20], [20, 10], [10, 20]],
        [[True, 10], [20, 10], [20, 20], [10, 20]],
        [[10.1, 10], [20, 10], [20, 20], [10, 20]],
    ],
)
def test_invalid_boundary_is_never_drawn(points):
    assert validate_boundary(points, 100, 100) == ()
    asset = photo()
    report = {**inspect_geometry(asset), "boundary": points}
    assert describe_geometry(report, asset.sha256)[0] == "Not available"

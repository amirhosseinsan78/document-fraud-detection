from dataclasses import replace

import pytest

from euroid_forensics.document_validation.profiles import (
    DOCUMENT_PROFILES,
    KTP_PROFILE,
    ProfileRegistry,
)
from euroid_forensics.document_validation.templates import TemplateRegistry
from euroid_forensics.domain.ktp_intake import FIELDS, PROFILE, PROFILE_REVISION


def test_exact_rule_profile_is_not_a_visual_template():
    profile = DOCUMENT_PROFILES.require(PROFILE, PROFILE_REVISION)
    assert profile is KTP_PROFILE
    assert profile.fields == FIELDS
    assert profile.ocr_adapter == "ktp"
    assert not profile.visual_template_available
    assert TemplateRegistry().lookup("IDN", PROFILE_REVISION) is None
    assert profile.assess_consistency({}) == KTP_PROFILE.assess_consistency({})


@pytest.mark.parametrize(
    "scope, revision",
    [
        ("unknown", PROFILE_REVISION),
        (PROFILE, "unknown"),
        (PROFILE, None),
        (PROFILE, []),
    ],
)
def test_no_guess_for_unknown_profile(scope, revision):
    assert DOCUMENT_PROFILES.lookup(scope, revision) is None
    with pytest.raises(ValueError, match="Unsupported"):
        DOCUMENT_PROFILES.require(scope, revision)


def test_registry_supports_distinct_revisions_but_rejects_duplicates():
    future = replace(KTP_PROFILE, revision="test-only next revision")
    registry = ProfileRegistry((KTP_PROFILE, future))
    assert registry.lookup(PROFILE, future.revision) is future
    assert DOCUMENT_PROFILES.lookup(PROFILE, future.revision) is None
    with pytest.raises(ValueError, match="Duplicate"):
        ProfileRegistry((KTP_PROFILE, KTP_PROFILE))

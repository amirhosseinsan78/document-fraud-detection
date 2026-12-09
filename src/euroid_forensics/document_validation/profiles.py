"""Explicit document rule profiles, separate from verified visual templates."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from euroid_forensics.document_validation.ktp_consistency import assess_ktp_consistency
from euroid_forensics.domain.ktp_intake import (
    FIELDS,
    PROFILE,
    PROFILE_REVISION,
    Field,
    validate_fields,
)


@dataclass(frozen=True)
class DocumentProfile:
    scope: str
    revision: str
    country: str
    country_label: str
    document_label: str
    fields: tuple[Field, ...]
    validate_fields: Callable
    assess_consistency: Callable
    ocr_adapter: str
    visual_template_available: bool = False


class ProfileRegistry:
    """Resolve exact stored scope and rule revision; never guess a fallback."""

    def __init__(self, profiles: Iterable[DocumentProfile] = ()):
        self._profiles = {}
        for profile in profiles:
            key = (profile.scope, profile.revision)
            if key in self._profiles:
                raise ValueError("Duplicate document rule profile.")
            self._profiles[key] = profile

    def profiles(self):
        return tuple(self._profiles.values())

    def lookup(self, scope, revision):
        if not isinstance(scope, str) or not isinstance(revision, str):
            return None
        return self._profiles.get((scope, revision))

    def require(self, scope, revision):
        profile = self.lookup(scope, revision)
        if profile is None:
            raise ValueError(
                "Unsupported document rule profile or revision. Use a compatible review workspace."
            )
        return profile


KTP_PROFILE = DocumentProfile(
    scope=PROFILE,
    revision=PROFILE_REVISION,
    country="IDN",
    country_label="Indonesia",
    document_label="KTP-el WNI - Physical national identity card",
    fields=FIELDS,
    validate_fields=validate_fields,
    assess_consistency=assess_ktp_consistency,
    ocr_adapter="ktp",
)
DOCUMENT_PROFILES = ProfileRegistry((KTP_PROFILE,))

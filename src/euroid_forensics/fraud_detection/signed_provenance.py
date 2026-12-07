"""Validate embedded C2PA claims against local trust lists on original photo bytes."""

import json
from importlib.resources import files
from io import BytesIO

C2PA_CHECK = "Signed provenance (C2PA)"
NOT_VERIFIED = "Not verified"
TRUST_LIST_REVISION = "f4ee91501001285083b3fdded4cc1785c134a954"
TRUST_LIST_SOURCE = f"https://github.com/c2pa-org/conformance-public/blob/{TRUST_LIST_REVISION}"
SIGNATURE_VALIDATED = "claimSignature.validated"
SIGNER_TRUSTED = "signingCredential.trusted"
SIGNER_UNTRUSTED = "signingCredential.untrusted"
BINDING_MISMATCHES = {"assertion.dataHash.mismatch", "assertion.boxesHash.mismatch"}


def _trust_anchors() -> list[dict[str, str]]:
    directory = files("euroid_forensics").joinpath("assets", "c2pa")
    return [
        {
            "trust_kind": kind,
            "trust_uri": f"{TRUST_LIST_SOURCE}/trust-list/{name}",
            "trust_anchors": directory.joinpath(name).read_text(encoding="utf-8"),
        }
        for kind, name in (
            ("manifest", "C2PA-TRUST-LIST.pem"),
            ("tsa", "C2PA-TSA-TRUST-LIST.pem"),
        )
    ]


def validate_signed_provenance(data: bytes, mime_type: str) -> tuple[str, str, str]:
    try:
        from c2pa import C2paError, Context, Reader
    except (ImportError, OSError):
        return (C2PA_CHECK, NOT_VERIFIED, "The local C2PA verifier is unavailable.")

    try:
        context = Context.from_dict(
            {
                "trust": {"anchors": _trust_anchors()},
                "verify": {
                    "verify_after_reading": True,
                    "verify_trust": True,
                    "verify_timestamp_trust": True,
                    "remote_manifest_fetch": False,
                    "ocsp_fetch": False,
                },
            }
        )
    except (C2paError, OSError, ValueError):
        return (C2PA_CHECK, NOT_VERIFIED, "The local C2PA trust configuration could not be loaded.")

    try:
        with context, Reader(mime_type, BytesIO(data), context=context) as reader:
            report = json.loads(reader.json())
    except C2paError.ManifestNotFound:
        return (C2PA_CHECK, "Unsigned", "No embedded C2PA manifest was found.")
    except (C2paError.Manifest, C2paError.Decoding, C2paError.Signature, C2paError.Verify):
        return (
            C2PA_CHECK,
            "Invalid signature",
            "The embedded C2PA manifest could not be validated.",
        )
    except C2paError as exc:
        # The pinned SDK also emits a generic C2paError for offline remote-only assets.
        if isinstance(exc, C2paError.RemoteManifest) or str(exc).startswith("Remote:"):
            return (
                C2PA_CHECK,
                NOT_VERIFIED,
                "This photo references a remote C2PA manifest. It was not fetched.",
            )
        return (C2PA_CHECK, NOT_VERIFIED, "The verifier could not read the C2PA information.")
    except ValueError:
        return (C2PA_CHECK, NOT_VERIFIED, "The verifier returned an unreadable validation report.")

    state = report.get("validation_state")
    results = report.get("validation_results") or {}
    active = results.get("activeManifest") or {}
    failures = {entry["code"] for entry in active.get("failure", [])}
    successes = {entry["code"] for entry in active.get("success", [])}
    if state == "Invalid":
        if failures & BINDING_MISMATCHES:
            return (
                C2PA_CHECK,
                "Invalid signature",
                "The signed content binding does not match this photo.",
            )
        return (
            C2PA_CHECK,
            "Invalid signature",
            "The active C2PA manifest or its signature failed validation.",
        )
    if state == "Trusted" and {SIGNATURE_VALIDATED, SIGNER_TRUSTED} <= successes and not failures:
        return (
            C2PA_CHECK,
            "Valid signature",
            "The signature and photo binding validated with a trusted signer.",
        )
    if state == "Valid" and SIGNATURE_VALIDATED in successes and failures == {SIGNER_UNTRUSTED}:
        return (
            C2PA_CHECK,
            "Signer untrusted",
            "The signature and photo binding validated. The signer is outside the local trust list.",
        )
    return (C2PA_CHECK, NOT_VERIFIED, "The verifier returned an incomplete validation result.")

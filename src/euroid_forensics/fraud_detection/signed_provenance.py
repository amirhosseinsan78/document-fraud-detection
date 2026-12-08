"""Validate embedded C2PA claims against local trust lists on original photo bytes."""

import json
from dataclasses import dataclass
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
BINDING_MISMATCH_EVIDENCE = "The signed content binding does not match this photo."
INVALID_SIGNATURE = "Invalid signature"
SIGNATURE_FAILURE_EVIDENCE = {
    "signingCredential.ocsp.revoked": "The signer certificate was reported as revoked.",
    "claimSignature.outsideValidity": "The signer certificate was outside its validity period.",
    "signingCredential.invalid": "The signer certificate did not meet C2PA requirements.",
    "claimSignature.mismatch": "The cryptographic signature did not match the claim.",
}


@dataclass(frozen=True)
class SignatureValidation:
    status: str
    evidence: str
    binding_mismatch: bool = False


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


def validate_signed_provenance(data: bytes, mime_type: str) -> SignatureValidation:
    try:
        from c2pa import C2paError, Context, Reader
    except (ImportError, OSError):
        return SignatureValidation(NOT_VERIFIED, "The local C2PA verifier is unavailable.")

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
        return SignatureValidation(
            NOT_VERIFIED, "The local C2PA trust configuration could not be loaded."
        )

    try:
        with context, Reader(mime_type, BytesIO(data), context=context) as reader:
            report = json.loads(reader.json())
    except C2paError.ManifestNotFound:
        return SignatureValidation("Unsigned", "No embedded C2PA manifest was found.")
    except (C2paError.Manifest, C2paError.Decoding, C2paError.Signature, C2paError.Verify):
        return SignatureValidation(
            INVALID_SIGNATURE,
            "The embedded C2PA manifest could not be validated.",
        )
    except C2paError as exc:
        # The pinned SDK also emits a generic C2paError for offline remote-only assets.
        if isinstance(exc, C2paError.RemoteManifest) or str(exc).startswith("Remote:"):
            return SignatureValidation(
                NOT_VERIFIED,
                "This photo references a remote C2PA manifest. It was not fetched.",
            )
        return SignatureValidation(
            NOT_VERIFIED, "The verifier could not read the C2PA information."
        )
    except ValueError:
        return SignatureValidation(
            NOT_VERIFIED, "The verifier returned an unreadable validation report."
        )

    state = report.get("validation_state")
    results = report.get("validation_results") or {}
    active = results.get("activeManifest") or {}
    failures = {entry["code"] for entry in active.get("failure", [])}
    successes = {entry["code"] for entry in active.get("success", [])}
    if state == "Invalid":
        if failures & BINDING_MISMATCHES:
            return SignatureValidation(
                INVALID_SIGNATURE, BINDING_MISMATCH_EVIDENCE, binding_mismatch=True
            )
        evidence = next(
            (reason for code, reason in SIGNATURE_FAILURE_EVIDENCE.items() if code in failures),
            "The active C2PA manifest or its signature failed validation.",
        )
        return SignatureValidation(INVALID_SIGNATURE, evidence)
    if state == "Trusted" and {SIGNATURE_VALIDATED, SIGNER_TRUSTED} <= successes and not failures:
        return SignatureValidation(
            "Valid signature",
            "The signature and photo binding validated with a trusted signer.",
        )
    if state == "Valid" and SIGNATURE_VALIDATED in successes and failures == {SIGNER_UNTRUSTED}:
        return SignatureValidation(
            "Signer untrusted",
            "The signature and photo binding validated. The signer is outside the local trust list.",
        )
    return SignatureValidation(
        NOT_VERIFIED, "The verifier returned an incomplete validation result."
    )

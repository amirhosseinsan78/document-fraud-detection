import hashlib
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO

import c2pa
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ObjectIdentifier
from PIL import Image

from euroid_forensics.fraud_detection import signed_provenance
from euroid_forensics.fraud_detection.provenance import inspect_file


@pytest.fixture(scope="module")
def signer_material():
    root_key = ec.generate_private_key(ec.SECP256R1())
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic C2PA Test CA")])
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic C2PA Test Signer")])
    now = datetime.now(timezone.utc)

    def certificate(key, subject, is_ca):
        return (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(root_name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), critical=True)
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.KeyUsage(True, False, False, False, False, is_ca, is_ca, None, None),
                critical=True,
            )
        )

    root = certificate(root_key, root_name, True).sign(root_key, hashes.SHA256())
    leaf = (
        certificate(leaf_key, leaf_name, False)
        .add_extension(
            x509.ExtendedKeyUsage([ObjectIdentifier("1.3.6.1.5.5.7.3.36")]), critical=False
        )
        .sign(root_key, hashes.SHA256())
    )
    root_pem = root.public_bytes(serialization.Encoding.PEM)
    chain = leaf.public_bytes(serialization.Encoding.PEM) + root_pem
    key = leaf_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    anchors = [
        {
            "trust_kind": "manifest",
            "trust_uri": "urn:test:synthetic-c2pa-root",
            "trust_anchors": root_pem.decode("ascii"),
        }
    ]
    return anchors, chain, key


def _photo(format, color="blue"):
    with BytesIO() as stream:
        Image.new("RGB", (100, 100), color).save(stream, format=format)
        return stream.getvalue()


def _sign(photo, mime_type, signer_material, *, remote_only=False):
    anchors, chain, key = signer_material
    settings = {
        "trust": {"anchors": anchors},
        "verify": {"remote_manifest_fetch": False, "ocsp_fetch": False},
        "builder": {"thumbnail": {"enabled": False}, "intent": {"create": "digitalCapture"}},
    }
    claim = {"claim_generator_info": [{"name": "Synthetic test"}], "title": "Generated fixture"}
    with (
        c2pa.Context.from_dict(settings) as context,
        c2pa.Builder(claim, context=context) as builder,
        c2pa.Signer.from_info(c2pa.C2paSignerInfo("es256", chain, key, None)) as signer,
        BytesIO(photo) as source,
        BytesIO() as output,
    ):
        if remote_only:
            builder.set_no_embed()
            builder.set_remote_url("https://example.invalid/synthetic.c2pa")
        builder.sign(signer, mime_type, source, output)
        return output.getvalue()


def _check(photo):
    report = inspect_file(photo, hashlib.sha256(photo).hexdigest())
    assert report["status"] == "Inconclusive"
    checks = {name: (status, explanation) for name, status, explanation in report["checks"]}
    assert checks["File structure"][0] == "Readable"
    return checks["Signed provenance (C2PA)"]


@pytest.mark.parametrize("format,mime_type", [("JPEG", "image/jpeg"), ("PNG", "image/png")])
def test_file_checks_validate_the_embedded_signature_and_signer_trust(
    format, mime_type, signer_material, monkeypatch
):
    unsigned = _photo(format)
    signed = _sign(unsigned, mime_type, signer_material)
    assert _check(unsigned)[0] == "Unsigned"
    assert _check(signed)[0] == "Signer untrusted"

    monkeypatch.setattr(signed_provenance, "_trust_anchors", lambda: signer_material[0])
    assert _check(signed)[0] == "Valid signature"


def test_invalid_binding_beats_an_untrusted_signer(signer_material, monkeypatch):
    signed = _sign(_photo("PNG"), "image/png", signer_material)
    replacement = _photo("PNG", color="red")

    def idat(data):
        chunk_type = data.index(b"IDAT")
        start = chunk_type - 4
        length = int.from_bytes(data[start:chunk_type], "big")
        return start, chunk_type + 8 + length

    start, end = idat(signed)
    new_start, new_end = idat(replacement)
    changed = signed[:start] + replacement[new_start:new_end] + signed[end:]
    report = inspect_file(changed, hashlib.sha256(changed).hexdigest())
    assert report["c2pa_binding_mismatch"] is True
    assert _check(changed) == (
        "Invalid signature",
        "The signed content binding does not match this photo.",
    )
    monkeypatch.setattr(signed_provenance, "_trust_anchors", lambda: signer_material[0])
    assert _check(changed)[0] == "Invalid signature"


def test_remote_only_manifest_is_not_reported_as_unsigned(signer_material):
    remote = _sign(_photo("JPEG"), "image/jpeg", signer_material, remote_only=True)
    status, reason = _check(remote)
    assert status == "Not verified"
    assert "remote C2PA manifest" in reason
    assert "example.invalid" not in reason


def test_unreadable_trust_configuration_is_not_reported_as_unsigned(monkeypatch):
    def unavailable():
        raise FileNotFoundError

    monkeypatch.setattr(signed_provenance, "_trust_anchors", unavailable)
    assert _check(_photo("JPEG"))[0] == "Not verified"


@pytest.mark.parametrize(
    "failure, evidence",
    [
        ("claimSignature.outsideValidity", "outside its validity period"),
        ("claimSignature.mismatch", "did not match the claim"),
    ],
)
def test_c2pa_reports_specific_signature_failure_as_provenance_review(
    signer_material, monkeypatch, failure, evidence
):
    signed = _sign(_photo("JPEG"), "image/jpeg", signer_material)
    verifier_report = {
        "validation_state": "Invalid",
        "validation_results": {"activeManifest": {"failure": [{"code": failure}]}},
    }
    monkeypatch.setattr(c2pa.Reader, "json", lambda _: json.dumps(verifier_report))
    report = inspect_file(signed, hashlib.sha256(signed).hexdigest())
    assert not report.get("c2pa_binding_mismatch")
    name, status, detail = report["checks"][-1]
    assert name == "Signed provenance (C2PA)"
    assert status == "Invalid signature"
    assert evidence in detail

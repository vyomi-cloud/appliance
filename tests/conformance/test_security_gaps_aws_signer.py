"""AWS Signer: real asymmetric signatures wherever `cryptography` exists, a LABELLED HMAC stand-in otherwise, and the Nano loaders ship the Pyodide
`cryptography` package so Nano takes the real path. (The Pyodide 0.26.2 / cryptography 42.0.5 sign+verify was exercised under Node Pyodide; a browser run is
a manual check, see docs/architecture/v4.0/branches/security-gaps-aws.md.)
Run: CLOUDLEARN_STATE_FILE=/tmp/x.sqlite3 PYTHONPATH=. python3 -m pytest tests/conformance/test_security_gaps_aws_signer.py -q"""
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile

import pytest

from core import signer_core

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _Store:
    def __init__(self):
        self.account = {}

    def persist(self):
        pass


def call(s, method, path, body=None):
    o = signer_core.dispatch(s, method, path, json.dumps(body or {}).encode())
    return o["status"], json.loads(o["body"] or b"{}")


@pytest.mark.skipif(not signer_core.HAVE_CRYPTO, reason="needs cryptography")
@pytest.mark.parametrize("platform,scheme,digest", [("AWSLambda-SHA384-ECDSA", "vyomi-ecdsa-p384-sha384", "sha384"), ("AmazonFreeRTOS-Default", "vyomi-ecdsa-p256-sha256", "sha256"),
                                                    ("AmazonFreeRTOS-TI-CC3220SF", "vyomi-rsa2048-sha256", "sha256")])
def test_real_signatures_verify_outside_the_simulator(platform, scheme, digest):
    s = _Store()
    assert call(s, "PUT", "/signing-profiles/pp", {"platformId": platform})[0] == 200
    assert call(s, "GET", "/signing-profiles/pp")[1]["vyomiSignatureScheme"] == scheme
    st, sp = call(s, "POST", "/signing-jobs/with-payload", {"profileName": "pp", "payload": base64.b64encode(b"hello").decode()})
    assert st == 200 and sp["metadata"]["signatureScheme"] == scheme
    pub = call(s, "GET", "/vyomi/signing-profiles/pp/public-key")[1]["publicKeyPem"]
    if shutil.which("openssl"):
        with tempfile.TemporaryDirectory() as d:
            open(d + "/pub.pem", "w").write(pub)
            open(d + "/sig", "wb").write(base64.b64decode(sp["signature"]))
            open(d + "/payload", "wb").write(b"hello")
            out = subprocess.run(["openssl", "dgst", "-" + digest, "-verify", d + "/pub.pem", "-signature", d + "/sig", d + "/payload"], capture_output=True, text=True)
        assert "Verified OK" in out.stdout, out.stdout + out.stderr
    # a different payload must not verify with that signature
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, padding
    k = serialization.load_pem_public_key(pub.encode())
    h = hashes.SHA384() if digest == "sha384" else hashes.SHA256()
    sig = base64.b64decode(sp["signature"])
    with pytest.raises(InvalidSignature):
        k.verify(sig, b"tampered", padding.PKCS1v15(), h) if scheme.startswith("vyomi-rsa") else k.verify(sig, b"tampered", ec.ECDSA(h))


def test_without_cryptography_the_hmac_standin_is_labelled_never_presented_as_real(monkeypatch):
    monkeypatch.setattr(signer_core, "HAVE_CRYPTO", False)
    s = _Store()
    call(s, "PUT", "/signing-profiles/hh", {"platformId": "AWSLambda-SHA384-ECDSA"})
    prof = call(s, "GET", "/signing-profiles/hh")[1]
    assert prof["vyomiSignatureScheme"] == signer_core.SCHEME == "vyomi-hmac-sha256-standin"
    sp = call(s, "POST", "/signing-jobs/with-payload", {"profileName": "hh", "payload": base64.b64encode(b"x").decode()})[1]
    assert sp["metadata"]["signatureScheme"] == signer_core.SCHEME
    st, pk = call(s, "GET", "/vyomi/signing-profiles/hh/public-key")
    assert st == 404 and "HMAC stand-in" in pk["message"]


def test_nano_loaders_ship_the_pyodide_cryptography_package():
    for rel in ("wasm/nano-boot.js", "wasm/relay/relay-shared-worker.js", "wasm/relay/nano-endpoint.html"):
        src = open(os.path.join(ROOT, rel)).read()
        assert re.search(r'loadPackage\("cryptography"\)', src), rel
    assert '"cryptography"' in open(os.path.join(ROOT, "wasm/fetch_pyodide.py")).read()
    # the cores vendored to Nano are the canonical ones (one engine, both substrates)
    assert open(os.path.join(ROOT, "core/signer_core.py")).read() in open(os.path.join(ROOT, "wasm/core/signer_core.py")).read()

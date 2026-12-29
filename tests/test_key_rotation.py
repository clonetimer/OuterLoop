import argparse
import json
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from outerloop.cli import main
from outerloop.identity import sha256_bytes
from outerloop.key_rotation import resolve_release_pin, rotate_key
from outerloop.release_evidence import pack_release, review_request
from outerloop.sbom import create_python_environment_sbom
from outerloop.signing import generate_ed25519_keypair, sign_artifact


def cli(*args):
    with patch.object(sys, "argv", ["outerloop", *map(str, args)]):
        return main()


@pytest.fixture
def keys(tmp_path):
    secret = [tmp_path / f"key{i}.pem" for i in range(4)]
    public = [tmp_path / f"key{i}.pub" for i in range(4)]
    pins = [
        generate_ed25519_keypair(s, p)["public_key_sha256"]
        for s, p in zip(secret, public, strict=True)
    ]
    return secret, public, pins


@pytest.fixture
def chain(tmp_path, keys):
    secrets, public, pins = keys
    folders = [tmp_path / "one", tmp_path / "two"]
    for i, output in enumerate(folders):
        rotate_key(
            folders[:i],
            public[i],
            pins[0],
            i,
            private_key=secrets[i],
            next_public_key=public[i + 1],
            output=output,
        )
    return argparse.Namespace(
        rotation_chain=folders,
        public_key=public[2],
        trusted_key_sha256=pins[0],
        expected_generation=2,
        expected_rotation_sha256=None,
    )


def test_cli_rotates_and_verifies_only_public_files(tmp_path, keys, capsys):
    secrets, public, pins = keys
    before = [path.read_bytes() for path in secrets + public]
    path = tmp_path / "first"
    assert (
        cli(
            "audit-rotate",
            "--expected-generation",
            0,
            "--public-key",
            public[0],
            "--private-key",
            secrets[0],
            "--trusted-key-sha256",
            pins[0],
            "--next-public-key",
            public[1],
            "--output",
            path,
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result == {
        "generation": 1,
        "public_key_sha256": pins[1],
        "rotation_sha256": sha256_bytes((path / "rotation.json").read_bytes()),
    }
    assert {p.name for p in path.iterdir()} == {
        "previous.pub.pem",
        "rotation.json",
        "rotation.sig.json",
    }
    assert before == [p.read_bytes() for p in secrets + public]
    for p in secrets:
        p.unlink()
    assert (
        cli(
            "audit-chain",
            "--expected-generation",
            1,
            "--public-key",
            public[1],
            "--trusted-key-sha256",
            pins[0],
            "--rotation-chain",
            path,
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == result


@pytest.mark.parametrize(
    "problem",
    [
        "truncated",
        "out_of_order",
        "missing_generation",
        "wrong_root",
        "substituted_current",
        "retired_key",
        "altered_body",
        "changed_signature",
        "duplicate_signature_field",
        "symlink",
        "unlisted_file",
        "wrong_checkpoint",
        "absent_chain",
    ],
)
def test_chain_declines_incomplete_or_altered_evidence(chain, keys, problem):
    _, public, pins = keys
    one, two = chain.rotation_chain
    assert resolve_release_pin(chain) == pins[2]
    if problem == "truncated":
        chain.rotation_chain = [one]
        chain.public_key = public[1]
    elif problem == "out_of_order":
        chain.rotation_chain.reverse()
    elif problem == "missing_generation":
        chain.expected_generation = None
    elif problem == "wrong_root":
        chain.trusted_key_sha256 = pins[1]
    elif problem == "substituted_current":
        chain.public_key = public[3]
    elif problem == "retired_key":
        chain.public_key = public[0]
    elif problem == "altered_body":
        (two / "rotation.json").write_bytes(b"{}")
    elif problem == "changed_signature":
        (two / "rotation.sig.json").write_bytes((one / "rotation.sig.json").read_bytes())
    elif problem == "duplicate_signature_field":
        sig = two / "rotation.sig.json"
        sig.write_bytes(b'{"algorithm":"bad",' + sig.read_bytes()[1:])
    elif problem == "symlink":
        old = one / "previous.pub.pem"
        old.unlink()
        old.symlink_to(public[0])
    elif problem == "unlisted_file":
        (two / "info.txt").touch()
    elif problem == "wrong_checkpoint":
        chain.expected_rotation_sha256 = sha256_bytes((one / "rotation.json").read_bytes())
    else:
        chain.rotation_chain = None
    with pytest.raises(ValueError):
        resolve_release_pin(chain)


@pytest.mark.parametrize(
    "field,value",
    [
        ("generation", 1),
        ("previous_record_sha256", "a" * 64),
        ("kind", "other"),
    ],
)
def test_even_a_signed_statement_must_bind_the_exact_history(chain, keys, field, value):
    two = chain.rotation_chain[1]
    body, sig = two / "rotation.json", two / "rotation.sig.json"
    record = json.loads(body.read_bytes())
    record[field] = value
    body.write_bytes((json.dumps(record, sort_keys=True, indent=2) + "\n").encode())
    sig.unlink()
    sign_artifact(body, keys[0][1], sig)
    with pytest.raises(ValueError, match="does not authorize"):
        resolve_release_pin(chain)


@pytest.mark.parametrize(
    "problem", ["wrong_signer", "retired", "noncanonical", "nested", "existing"]
)
def test_failed_rotation_never_publishes_an_invalid_record(tmp_path, chain, keys, problem):
    secrets, public, pins = keys
    out = tmp_path / "three"
    if problem == "noncanonical":
        public[3].write_bytes(public[0].read_bytes() + b"\n")
    elif problem == "nested":
        out = chain.rotation_chain[0] / "three"
    elif problem == "existing":
        out.mkdir()
    assert (
        cli(
            "audit-rotate",
            "--expected-generation",
            2,
            "--public-key",
            public[2],
            "--private-key",
            secrets[0 if problem == "wrong_signer" else 2],
            "--trusted-key-sha256",
            pins[0],
            "--rotation-chain",
            *chain.rotation_chain,
            "--next-public-key",
            public[0 if problem == "retired" else 3],
            "--output",
            out,
        )
        == 3
    )
    assert not list(out.iterdir()) if problem == "existing" else not out.exists()
    assert resolve_release_pin(chain) == pins[2]


def test_rotated_release_verification_preserves_full_replay(tmp_path, chain, keys):
    secrets, public, pins = keys
    source, bundle, approval = tmp_path / "inputs", tmp_path / "bundle", tmp_path / "review.json"
    source.mkdir()
    for arm, score in (("r0", 0.2), ("r1", 0.8)):
        rows = [{"score": score, "item_id": str(i)} for i in range(30)]
        (source / f"{arm}.json").write_bytes(json.dumps(rows).encode())
    inventory = create_python_environment_sbom(
        distributions=[SimpleNamespace(metadata={"Name": "sample"}, version="1", requires=[])]
    )
    (source / "outerloop-image.spdx.json").write_bytes(json.dumps(inventory).encode())
    (source / "image-digest.txt").write_bytes(b"sha256:" + b"a" * 64)
    assert (
        cli(
            "compare",
            "--r0",
            source / "r0.json",
            "--r1",
            source / "r1.json",
            "--safety-passed",
            "--campaign-id",
            "synthetic",
            "--output",
            source / "compare.json",
        )
        == 3
    )
    form = review_request({path.name: path.read_bytes() for path in source.iterdir()})
    form.update(reviewer="fixture", approval_record="test", decision="approve", safety_passed=True)
    approval.write_bytes(json.dumps(form).encode())
    pack_release(source, approval, secrets[2], bundle)
    command = [
        "release-verify",
        "--campaign-id",
        "synthetic",
        "--bundle",
        bundle,
        "--public-key",
        public[2],
        "--trusted-key-sha256",
        pins[0],
    ]
    assert cli(*command) == 3
    assert cli(*command, "--rotation-chain", *chain.rotation_chain) == 3
    command.extend(
        [
            "--rotation-chain",
            *chain.rotation_chain,
            "--expected-generation",
            2,
            "--expected-rotation-sha256",
            sha256_bytes((tmp_path / "two" / "rotation.json").read_bytes()),
        ]
    )
    assert cli(*command) == 0
    (bundle / "r1.json").write_bytes(b"[]")
    assert cli(*command) == 3

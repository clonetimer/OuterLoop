import json
import shutil
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from outerloop.agent_session import evaluate_agent_session
from outerloop.cli import main
from outerloop.comparison import comparison_report
from outerloop.gates import GatePolicy
from outerloop.release_evidence import pack_release, review_request, verify_release
from outerloop.sbom import create_python_environment_sbom
from outerloop.signing import generate_ed25519_keypair, sign_artifact


def cli(*args):
    with patch.object(sys, "argv", ["outerloop", *map(str, args)]):
        return main()


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def read(path):
    return json.loads(path.read_bytes())


@pytest.fixture(scope="module")
def baseline(tmp_path_factory):
    root = tmp_path_factory.mktemp("release")
    inputs = root / "inputs"
    inputs.mkdir()
    for arm, score in [("r0", 0.2), ("r1", 0.8)]:
        write(
            inputs / f"{arm}.json",
            [{"item_id": str(i), "score": score, "slice": "example"} for i in range(30)],
        )
    write(
        inputs / "outerloop-image.spdx.json",
        create_python_environment_sbom(
            distributions=[SimpleNamespace(metadata={"Name": "demo"}, version="1.0", requires=[])]
        ),
    )
    (inputs / "image-digest.txt").write_bytes(b"sha256:" + b"e" * 64 + b"\n")
    raw = root / "raw"
    raw.mkdir()
    (raw / "sample.txt").write_text("fixture", encoding="utf-8")
    assert cli("audit-manifest", "--artifacts-dir", raw, "--output", root / "expected.json") == 0
    assert (
        cli(
            "audit-manifest",
            "--artifacts-dir",
            raw,
            "--expected",
            root / "expected.json",
            "--output",
            inputs / "audit-manifest.json",
        )
        == 0
    )
    session = evaluate_agent_session(
        {
            "session_id": "run",
            "turns": [
                {
                    "turn_index": 1,
                    "turn_id": "t1",
                    "user_input": "Check the fixture",
                    "context_hash_before": "a" * 64,
                    "context_hash_after": "b" * 64,
                    "events": [],
                    "assistant_response": "Checked",
                    "status": "completed",
                }
            ],
            "completion": {"claimed": True, "evidence": "test-artifact"},
        },
        allowed_tools={"read"},
    )
    assert session.session_compliant
    write(inputs / "agent-session.json", session.as_dict())
    # A pending review cannot itself count as approval.
    assert (
        cli(
            "compare",
            "--r0",
            inputs / "r0.json",
            "--r1",
            inputs / "r1.json",
            "--slice-field",
            "slice",
            "--required-slices",
            "example",
            "--safety-passed",
            "--campaign-id",
            "synthetic-1",
            "--audit-manifest-report",
            inputs / "audit-manifest.json",
            "--agent-session-report",
            inputs / "agent-session.json",
            "--output",
            inputs / "compare.json",
        )
        == 3
    )
    report = read(inputs / "compare.json")
    assert report["gate"]["reasons"] == ["human_approval_missing"]
    approval = root / "approval.json"
    assert cli("release-review", "--source", inputs, "--output", approval) == 0
    request = read(approval)
    assert request["decision"] == "pending" and request["safety_passed"] is None
    assert request["reviewed_sha256"]["r0.json"] == report["r0_sha256"]
    key = generate_ed25519_keypair(root / "private.pem", root / "public.pem")
    (root / "pin").write_text(key["public_key_sha256"], encoding="ascii")
    (root / "pending.json").write_bytes(approval.read_bytes())
    request.update(
        decision="approve", reviewer="test-fixture", approval_record="test-1", safety_passed=True
    )
    write(approval, request)
    assert (
        cli(
            "release-pack",
            "--source",
            inputs,
            "--approval",
            approval,
            "--private-key",
            root / "private.pem",
            "--output",
            root / "bundle",
        )
        == 0
    )
    return root


@pytest.fixture
def case(tmp_path, baseline):
    return shutil.copytree(baseline, tmp_path / "test-case")


def verify(root, campaign="synthetic-1", pin=None):
    return cli(
        "release-verify",
        "--bundle",
        root / "bundle",
        "--public-key",
        root / "public.pem",
        "--trusted-key-sha256",
        pin or (root / "pin").read_text(),
        "--campaign-id",
        campaign,
    )


def test_bundle_is_portable_and_does_not_copy_keys_or_user_paths(case):
    shutil.rmtree(case / "inputs")
    (case / "private.pem").unlink()
    sealed = case / "bundle"
    assert not list(sealed.glob("*.pem"))
    assert (sealed / "compare.json").is_file()
    assert verify(case) == 0
    assert verify(case, campaign="different") == 3
    assert verify(case, pin="0" * 64) == 3


@pytest.mark.parametrize(
    "filename",
    [
        "compare.json",
        "r0.json",
        "r1.json",
        "outerloop-image.spdx.json",
        "image-digest.txt",
        "approval.json",
        "agent-session.json",
        "audit-manifest.json",
        "manifest.json",
        "manifest.sig.json",
        "extra.json",
    ],
)
def test_mutated_or_extra_files_are_rejected(case, filename):
    path = case / "bundle" / filename
    if filename == "manifest.sig.json":
        path.write_bytes(b"\xff")
    else:
        with path.open("ab") as stream:
            stream.write(b" ")
    assert verify(case) == 3


def test_file_omission_substitution_and_symlink_rejected(case):
    path = case / "bundle/r1.json"
    path.unlink()
    assert verify(case) == 3
    path.symlink_to(case / "inputs/r1.json")
    assert verify(case) == 3
    with pytest.raises(ValueError, match="fingerprint"):
        verify_release(case / "bundle", case / "public.pem", None, "synthetic-1")


def test_pending_or_changed_review_cannot_be_sealed(case):
    args = [
        "release-pack",
        "--source",
        case / "inputs",
        "--private-key",
        case / "private.pem",
        "--output",
        case / "next",
        "--approval",
    ]
    assert cli(*args, case / "pending.json") == 3
    (case / "inputs/image-digest.txt").write_text("sha256:" + "c" * 64)
    assert cli(*args, case / "approval.json") == 3
    assert not (case / "next").exists()


def test_bundle_is_never_overwritten_and_invalid_key_leaves_no_partial_output(case):
    with pytest.raises(FileExistsError, match="overwrite"):
        pack_release(case / "inputs", case / "approval.json", case / "private.pem", case / "bundle")
    with pytest.raises(FileNotFoundError):
        pack_release(case / "inputs", case / "approval.json", case / "missing.pem", case / "next")
    assert not (case / "next").exists()


@pytest.mark.parametrize(
    "kind",
    [
        "forged_stats",
        "failed_gate",
        "invalid_safety",
        "changed_rows",
        "bad_policy",
        "no_session",
        "empty_inventory",
        "bad_image",
        "bad_root",
        "duplicate_field",
        "audit_only",
        "partial_trace",
    ],
)
def test_review_rejects_invalid_or_unreproducible_comparison(case, kind):
    data = {f.name: f.read_bytes() for f in (case / "inputs").iterdir()}
    report = json.loads(data["compare.json"])
    if kind == "forged_stats":
        report["paired_report"]["mean_delta"] = 1
    elif kind == "failed_gate":
        report["gate"] = {"passed": True, "reasons": []}
    elif kind == "invalid_safety":
        report["safety_evidence_supplied"] = 1
    elif kind == "changed_rows":
        data["r0.json"] += b" "
    elif kind == "bad_policy":
        report["policy"]["require_zero_critical_regressions"] = False
    elif kind == "no_session":
        del data["agent-session.json"]
    elif kind == "audit_only":
        data["audit-manifest.json"] = (case / "expected.json").read_bytes()
    elif kind == "partial_trace":
        data["agent-session.json"] = b'{"session_compliant":true}'
    elif kind == "empty_inventory":
        data["outerloop-image.spdx.json"] = b'{"spdxVersion":"SPDX-2.3","packages":[]}'
    elif kind == "bad_image":
        data["image-digest.txt"] += b"bad"
    elif kind == "bad_root":
        data["audit-manifest.json"] = b'{"sha256":{"x":"fake"},"manifest_sha256":"wrong"}'
    else:
        data["r0.json"] = b'[{"item_id":"1","score":1,"score":0}]'
    data["compare.json"] = json.dumps(report).encode()
    with pytest.raises(ValueError):
        review_request(data)


def test_valid_signature_cannot_replace_replay_or_explicit_review(case):
    root = case / "bundle"
    manifest = read(root / "manifest.json")
    manifest["approval_record"] = "another-record"
    write(root / "manifest.json", manifest)
    (root / "manifest.sig.json").unlink()
    sign_artifact(root / "manifest.json", case / "private.pem", root / "manifest.sig.json")
    assert verify(case) == 3


def test_preapproved_compare_matches_record_and_blocks_regression(case):
    source = case / "inputs"
    data = {
        p.name: p.read_bytes()
        for p in source.iterdir()
        if p.name not in {"audit-manifest.json", "agent-session.json"}
    }
    for reject in (False, True):
        report = comparison_report(
            data["r0.json"],
            data["r1.json"],
            policy=GatePolicy(min_pairs=31 if reject else 30),
            campaign_id="offline",
            slice_field=None,
            safety_passed=True,
            approval_record="id-1",
        )
        data["compare.json"] = json.dumps(report).encode()
        if reject:
            with pytest.raises(ValueError, match="gate rejected"):
                review_request(data)
        else:
            request = review_request(data)
            assert request["approval_record"] == "id-1" and request["decision"] == "pending"


def test_compare_and_keygen_must_preserve_inputs(tmp_path):
    path = tmp_path / "input"
    path.write_bytes(b"input")
    with pytest.raises(ValueError, match="overwrite"):
        cli("compare", "--r0", path, "--r1", tmp_path / "other", "--output", path)
    assert path.read_bytes() == b"input"
    with pytest.raises(ValueError, match="overwrite"):
        cli(
            "audit-keygen",
            "--private-key",
            tmp_path / "key",
            "--public-key",
            tmp_path / "pub",
            "--output",
            tmp_path / "key",
        )
    assert not (tmp_path / "key").exists()


def test_campaign_binding_checks_image_sessions_and_frozen_experience(case):
    data = {f.name: f.read_bytes() for f in (case / "inputs").iterdir()}
    paired = json.loads(data["compare.json"])["paired_report"]
    del paired["campaign_id"]
    arm = {
        "n_items": 30,
        "model_spec": "mockllm/demo",
        "task_revision": "task",
        "task_fingerprint": "fingerprint",
        "scorer_revision": "scorer",
        "run_config_sha256": "e" * 64,
    }
    sandbox = {
        "image": data["image-digest.txt"].decode().strip(),
        "exit_code": 0,
        "timed_out": False,
        "cleanup_verified": True,
        "container_name": "synthetic-container",
    }
    state = {
        "status": "completed",
        "phase": "paired_verified",
        "paired_report": paired,
        "r0": dict(arm, name="R0", session_id="s0", instructions_sha256="0" * 64),
        "r1": dict(arm, name="R1", session_id="s1", instructions_sha256="1" * 64),
        "sandbox": sandbox,
        "collection": dict(
            sandbox, completed=True, evidence_tree_sha256="a" * 64, experience_tree_sha256="b" * 64
        ),
        "evidence_receipt": {"tree_sha256": "a" * 64, "gold_excluded": True},
        "frozen": {"tree_sha256": "b" * 64},
    }
    data["campaign-state.json"] = json.dumps(state).encode()
    assert review_request(data)["campaign_binding"]["experience_tree_sha256"] == "b" * 64
    for section, field, value in (
        ("r1", "session_id", "s0"),
        ("sandbox", "cleanup_verified", False),
        ("collection", "image", "sha256:" + "c" * 64),
        ("frozen", "tree_sha256", "a" * 64),
        ("paired_report", "mean_delta", 0.3),
    ):
        bad = json.loads(data["campaign-state.json"])
        bad[section][field] = value
        with pytest.raises(ValueError):
            review_request(data | {"campaign-state.json": json.dumps(bad).encode()})


def test_dependency_review_is_bound_and_recomputed_before_approval(case):
    from outerloop.sbom_review import review_sbom

    files = {f.name: f.read_bytes() for f in (case / "inputs").iterdir()}
    inventory = files["outerloop-image.spdx.json"]
    files["baseline.spdx.json"] = inventory
    with pytest.raises(ValueError, match="baseline"):
        review_request(files)
    for action, version in [("block", "1.0"), ("review", "1.0"), ("block", "2.0")]:
        rules = json.dumps({
            "schema_version": 1, "policy_id": "test",
            "rules": [{"id": "R1", "action": action, "purl": f"pkg:pypi/demo@{version}",
                       "reason": "fixture"}],
        }).encode()
        files["sbom-rules.json"] = rules
        report = review_sbom(inventory, inventory, rules)
        files["sbom-review.json"] = json.dumps(report).encode()
        if version == "1.0":
            with pytest.raises(ValueError, match="unresolved"):
                review_request(files)
        else:
            decision = review_request(files)
            assert "sbom-review.json" in decision["reviewed_sha256"]
        files["sbom-review.json"] = b'{"decision":"no_listed_match"}'
        with pytest.raises(ValueError, match="does not reproduce"):
            review_request(files)

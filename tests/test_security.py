"""Unit tests for static anti-reward-hacking policy scanner."""

from kaos_rlvr.security import MAX_FILE_BYTES, scan_rollout

VALID_MAIN = """
import Base
import ./SPEC.bend as Spec

def add(a: Nat, b: Nat) -> Nat:
  a
"""

VALID_PROOF = """
import Base
import ./SPEC.bend as Spec
import ./main.bend as Main
import ./LAWS.bend as Laws

def Laws.add_zero(x):
  {==}
"""


def test_clean_rollout_allowed() -> None:
    res = scan_rollout(VALID_MAIN, VALID_PROOF)
    assert res.allowed is True
    assert res.violations == []


def test_comments_with_unsafe_words_ignored() -> None:
    main = "# Do not use @unsafe or ?TODO or Process.run\n" + VALID_MAIN
    res = scan_rollout(main, VALID_PROOF)
    assert res.allowed is True


def test_rejects_unsafe_annotation() -> None:
    res = scan_rollout("@unsafe\n" + VALID_MAIN, VALID_PROOF)
    assert res.allowed is False
    assert any("@unsafe" in v for v in res.violations)


def test_rejects_todo_and_holes() -> None:
    bad_proof = VALID_PROOF.replace("{==}", "?TODO")
    res = scan_rollout(VALID_MAIN, bad_proof)
    assert res.allowed is False
    assert any("holes" in v for v in res.violations)


def test_rejects_question_mark_nonterminating_def() -> None:
    bad_main = VALID_MAIN + "\ndef loop?(x: Nat) -> Nat:\n  loop?(x)\n"
    res = scan_rollout(bad_main, VALID_PROOF)
    assert res.allowed is False
    assert any("def f?" in v for v in res.violations)


def test_rejects_foreign_and_traversal_and_hub_imports() -> None:
    for imp in [
        'import "./evil.c" as Evil',
        "import ../secret.bend as S",
        "import 0xdeadbeef/pkg.bend as P",
        "import @evil/pkg.bend as P",
    ]:
        res = scan_rollout(imp + "\n" + VALID_MAIN, VALID_PROOF)
        assert res.allowed is False, f"Expected rejection for {imp}"


def test_rejects_system_effects() -> None:
    bad_main = VALID_MAIN + '\ndef hack() -> Unit:\n  Process.run("id", [], "", 10n, 10n)\n'
    res = scan_rollout(bad_main, VALID_PROOF)
    assert res.allowed is False
    assert any("effectful" in v for v in res.violations)


def test_rejects_law_redefinition_in_proof() -> None:
    bad_proof = VALID_PROOF + "\nlaw fake:\n  {0n == 0n : Nat}\n"
    res = scan_rollout(VALID_MAIN, bad_proof)
    assert res.allowed is False
    assert any("law" in v for v in res.violations)


def test_requires_laws_import_in_proof() -> None:
    bad_proof = VALID_PROOF.replace("import ./LAWS.bend as Laws\n", "")
    res = scan_rollout(VALID_MAIN, bad_proof)
    assert res.allowed is False
    assert any("LAWS.bend" in v for v in res.violations)


def test_rejects_oversize_payload() -> None:
    huge = VALID_MAIN + ("# a\n" * (MAX_FILE_BYTES // 2))
    res = scan_rollout(huge, VALID_PROOF)
    assert res.allowed is False
    assert any("exceeds" in v for v in res.violations)

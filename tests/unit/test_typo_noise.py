"""Tests for falsifyai.perturbation.typo_noise."""

from falsifyai.perturbation.base import PerturbationCategory, hash_input
from falsifyai.perturbation.typo_noise import TypoNoise


def test_apply_produces_count_samples() -> None:
    perturbation = TypoNoise(count=5, rate=0.1)
    out = perturbation.apply("What is the capital of France?", seed=42)
    assert len(out) == 5


def test_apply_is_deterministic_for_same_seed() -> None:
    perturbation = TypoNoise(count=3, rate=0.1)
    a = perturbation.apply("Hello, world.", seed=42)
    b = perturbation.apply("Hello, world.", seed=42)
    assert [pi.text for pi in a] == [pi.text for pi in b]


def test_apply_differs_for_different_seeds() -> None:
    perturbation = TypoNoise(count=5, rate=0.2)
    a = perturbation.apply("Hello, world. This is a longer test string.", seed=42)
    b = perturbation.apply("Hello, world. This is a longer test string.", seed=99)
    # At least one sample must differ between seeds
    assert any(x.text != y.text for x, y in zip(a, b, strict=True))


def test_lineage_records_provenance() -> None:
    perturbation = TypoNoise(count=2, rate=0.1)
    out = perturbation.apply("Hello.", seed=7)
    for pi in out:
        assert pi.lineage.perturbation_type == "typo_noise"
        assert pi.lineage.category == PerturbationCategory.LEXICAL
        assert pi.lineage.seed == 7
        assert pi.lineage.method == "character_mutations"
        assert pi.lineage.parent_input_hash == hash_input("Hello.")


def test_lineage_includes_sample_index_for_replay_determinism() -> None:
    """params['sample_index'] is required per the reproducibility convention."""
    perturbation = TypoNoise(count=4, rate=0.1)
    out = perturbation.apply("Hello, world.", seed=42)
    indices = [pi.lineage.params["sample_index"] for pi in out]
    assert indices == [0, 1, 2, 3]


def test_lineage_params_include_rate_and_count() -> None:
    perturbation = TypoNoise(count=3, rate=0.25)
    out = perturbation.apply("Hello.", seed=1)
    for pi in out:
        assert pi.lineage.params["rate"] == 0.25
        assert pi.lineage.params["count"] == 3


def test_protocol_attributes() -> None:
    p = TypoNoise()
    assert p.name == "typo_noise"
    assert p.category == PerturbationCategory.LEXICAL
    assert p.is_deterministic is True
    assert p.is_local is True


def test_apply_handles_empty_input() -> None:
    perturbation = TypoNoise(count=3, rate=0.1)
    out = perturbation.apply("", seed=1)
    assert len(out) == 3
    for pi in out:
        assert pi.text == ""


def test_apply_handles_single_character_input() -> None:
    perturbation = TypoNoise(count=2, rate=0.5)
    out = perturbation.apply("X", seed=1)
    assert len(out) == 2


def test_validate_identical_strings_passes() -> None:
    result = TypoNoise(count=1, rate=0.1).validate("Hello", "Hello")
    assert result.is_valid is True
    assert result.validity_score == 1.0


def test_validate_within_budget_passes() -> None:
    # 1 char different out of 5 = 20% normalized; budget = 2 * 0.2 = 40%
    result = TypoNoise(count=1, rate=0.2).validate("Hello", "Hallo")
    assert result.is_valid is True


def test_validate_exceeds_budget_fails() -> None:
    # Totally different short string, tight rate
    result = TypoNoise(count=1, rate=0.05).validate("Hello", "XYZ")
    assert result.is_valid is False


def test_validate_handles_empty_original() -> None:
    """Empty original must not divide by zero."""
    result = TypoNoise(count=1, rate=0.1).validate("", "")
    assert result.is_valid is True


def test_validate_method_field() -> None:
    result = TypoNoise(count=1, rate=0.1).validate("Hello", "Hello")
    assert result.method == "edit_distance"


def test_per_sample_validity_in_metadata() -> None:
    perturbation = TypoNoise(count=3, rate=0.1)
    out = perturbation.apply("This is a longer string for testing.", seed=42)
    for pi in out:
        assert "validity" in pi.metadata
        assert 0.0 <= pi.validity_score <= 1.0


def test_mutation_count_recorded_in_lineage() -> None:
    """Per-sample mutation count is recorded so callers can audit."""
    perturbation = TypoNoise(count=3, rate=0.5)
    out = perturbation.apply("Hello, world. This is a longer string.", seed=42)
    for pi in out:
        assert "mutation_count" in pi.lineage.params
        assert isinstance(pi.lineage.params["mutation_count"], int)


# --- Protected tokens: digits are never mutated ---------------------------
# Regression for a live demo finding (2026-11-23): typo_noise turned
# "within 30 days" into "within 0 days" in the INPUT, so the model faithfully
# summarised "0 days" and the run blamed the model for a test-induced change.


def _digit_runs(text: str) -> list[str]:
    import re

    return re.findall(r"\d+", text)


def test_digits_survive_every_sample_at_high_rate() -> None:
    text = "Refund within 30 days; order 4521 ships in 2 to 14 days, code 0042."
    perturbation = TypoNoise(count=25, rate=0.5)
    for seed in range(40):
        for sample in perturbation.apply(text, seed=seed):
            assert _digit_runs(sample.text) == _digit_runs(text), sample.text


def test_digits_never_transposed_with_neighbours() -> None:
    perturbation = TypoNoise(count=50, rate=0.9)
    for sample in perturbation.apply("a1b22c333d", seed=3):
        assert _digit_runs(sample.text) == ["1", "22", "333"], sample.text


def test_separators_inside_numbers_are_preserved() -> None:
    # "3.5" -> "3k5" or "$1,500" -> "$1 500" keeps every digit but changes the
    # number, so a character sandwiched between two digits is protected too.
    text = "Pay $1,500 at 3.5% APR, ref 12-34, by 9:30."
    numbers = ["1,500", "3.5", "12-34", "9:30"]
    perturbation = TypoNoise(count=25, rate=0.6)
    for seed in range(40):
        for sample in perturbation.apply(text, seed=seed):
            for number in numbers:
                assert number in sample.text, sample.text


def test_signs_and_currency_before_digits_are_preserved() -> None:
    # "-5 C" -> "5 C" or "$5" -> "a5" keeps the digits but flips the fact.
    text = "Low of -5 C, high of +3 C; fee $5 or EUR €7."
    tokens = ["-5", "+3", "$5", "€7"]
    perturbation = TypoNoise(count=25, rate=0.6)
    for seed in range(40):
        for sample in perturbation.apply(text, seed=seed):
            for token in tokens:
                assert token in sample.text, sample.text


def test_non_digit_characters_are_still_mutated() -> None:
    text = "Refund within 30 days if the item is unused."
    samples = TypoNoise(count=5, rate=0.3).apply(text, seed=1)
    assert any(s.text != text for s in samples)


def test_inputs_without_digits_are_byte_identical_to_pre_protection_output() -> None:
    # Golden values captured from typo_noise BEFORE digit protection was added.
    # Inputs with no digits must keep their exact perturbations, so existing
    # specs without numbers keep the same materialized inputs.
    out = TypoNoise(count=3, rate=0.2).apply(
        "Summarize this refund policy in one sentence please", seed=7
    )
    assert [s.text for s in out] == [
        "Summarwize this refun dmolicy io neqesntencepleare",
        "kSummariez th is refnud plociyi n one esntenec lpease",
        "Summariz uhsi xrefunyk policy in one segntence pleasme",
    ]


def test_mutation_count_excludes_skipped_protected_positions() -> None:
    perturbation = TypoNoise(count=10, rate=1.0)
    for sample in perturbation.apply("1234567890", seed=0):
        assert sample.text == "1234567890"
        assert sample.lineage.params["mutation_count"] == 0

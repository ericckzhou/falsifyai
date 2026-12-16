"""TypoNoise perturbation -- character-level mutations.

Each character position is mutated independently with probability ``rate``,
using one of: drop, insert, substitute, transpose. Resulting edit distance
is bounded around ``len(input) * rate``.

Numbers are protected: a mutation that would drop, replace, insert before, or
transpose a digit, a character between two digits ("3.5", "1,500"), or a sign
or currency mark before a digit ("-5", "$5"), is skipped. Typos should test
robustness to surface noise, not silently change the facts the task depends on.
"""

import string
from dataclasses import dataclass
from typing import ClassVar

import numpy as np

from falsifyai.perturbation.base import (
    PerturbationCategory,
    PerturbationLineage,
    PerturbedInput,
    ValidityResult,
    hash_input,
)

_INSERT_VOCAB = string.ascii_lowercase + " "


@dataclass(frozen=True)
class TypoNoise:
    """Character-level mutations: drop, insert, substitute, transpose."""

    count: int = 5
    rate: float = 0.05

    name: ClassVar[str] = "typo_noise"
    category: ClassVar[PerturbationCategory] = PerturbationCategory.LEXICAL
    is_deterministic: ClassVar[bool] = True
    is_local: ClassVar[bool] = True

    def apply(self, input_text: str, seed: int) -> list[PerturbedInput]:
        rng = np.random.default_rng(seed)
        parent_hash = hash_input(input_text)
        results: list[PerturbedInput] = []
        for sample_index in range(self.count):
            text, mutation_count = self._mutate_once(input_text, rng)
            validity = self._validity_from_count(input_text, mutation_count)
            lineage = PerturbationLineage(
                perturbation_type=self.name,
                category=self.category,
                method="character_mutations",
                seed=seed,
                params={
                    "sample_index": sample_index,
                    "rate": self.rate,
                    "count": self.count,
                    "mutation_count": mutation_count,
                },
                parent_input_hash=parent_hash,
            )
            results.append(
                PerturbedInput(
                    text=text,
                    lineage=lineage,
                    validity_score=validity.validity_score,
                    metadata={"validity": validity},
                )
            )
        return results

    def validate(self, original: str, perturbed: str) -> ValidityResult:
        distance = _levenshtein(original, perturbed)
        denom = max(len(original), 1)
        normalized = distance / denom
        is_valid = normalized <= 2.0 * self.rate
        score = max(0.0, 1.0 - normalized)
        return ValidityResult(
            is_valid=is_valid,
            validity_score=score,
            reason=(
                f"edit_distance={distance}, normalized={normalized:.3f}, "
                f"budget={2.0 * self.rate:.3f}"
            ),
            method="edit_distance",
        )

    def _mutate_once(self, text: str, rng: np.random.Generator) -> tuple[str, int]:
        """Apply per-character mutations probabilistically.

        Returns (mutated_text, count_of_mutations_applied).
        """
        if not text:
            return "", 0
        chars: list[str] = []
        mutation_count = 0
        i = 0
        n = len(text)
        while i < n:
            if rng.random() < self.rate:
                op = int(rng.integers(0, 4))
                prev_out = chars[-1] if chars else ""
                if _touches_protected(text, i, op, prev_out):
                    # Leave numbers intact: a typo must not change what the
                    # input says ("30 days" -> "0 days"). The RNG draws above
                    # still happen, so text without digits is byte-identical
                    # to the pre-protection behaviour.
                    chars.append(text[i])
                    i += 1
                    continue
                if op == 0:
                    # drop current
                    mutation_count += 1
                    i += 1
                    continue
                if op == 1:
                    # insert random char before current
                    chars.append(_INSERT_VOCAB[int(rng.integers(0, len(_INSERT_VOCAB)))])
                    chars.append(text[i])
                    mutation_count += 1
                    i += 1
                    continue
                if op == 2:
                    # substitute current with random char
                    chars.append(_INSERT_VOCAB[int(rng.integers(0, len(_INSERT_VOCAB)))])
                    mutation_count += 1
                    i += 1
                    continue
                if op == 3 and i + 1 < n:
                    # transpose current with next
                    chars.append(text[i + 1])
                    chars.append(text[i])
                    mutation_count += 1
                    i += 2
                    continue
            chars.append(text[i])
            i += 1
        return "".join(chars), mutation_count

    def _validity_from_count(self, original: str, mutation_count: int) -> ValidityResult:
        """Cheap per-sample validity using the known mutation count."""
        denom = max(len(original), 1)
        normalized = mutation_count / denom
        is_valid = normalized <= 2.0 * self.rate
        score = max(0.0, 1.0 - normalized)
        return ValidityResult(
            is_valid=is_valid,
            validity_score=score,
            reason=(
                f"mutation_count={mutation_count}, normalized={normalized:.3f}, "
                f"budget={2.0 * self.rate:.3f}"
            ),
            method="mutation_count",
        )


def _is_protected(ch: str) -> bool:
    """Characters typo_noise never alters. Digits carry facts (amounts,
    durations, ids) whose corruption changes the task, not just its surface."""
    return ch.isdecimal()


# A sign or currency mark directly before a digit is part of the number:
# "-5 C" -> "5 C" or "$5" -> "a5" changes the fact, not just the surface.
_NUMBER_PREFIXES = frozenset("-+$€£¥")


def _protected_at(text: str, j: int) -> bool:
    """Is ``text[j]`` a digit, or a sign/currency mark that a digit follows?"""
    if not 0 <= j < len(text):
        return False
    if _is_protected(text[j]):
        return True
    return text[j] in _NUMBER_PREFIXES and j + 1 < len(text) and _is_protected(text[j + 1])


def _touches_protected(text: str, i: int, op: int, prev_out: str) -> bool:
    """Would mutation ``op`` at position ``i`` alter a protected number?

    drop/insert-before/substitute affect ``text[i]``; transpose also moves
    ``text[i + 1]``. A character between two digits is part of the number
    ("3.5", "1,500"), so it is protected like a digit, as is a sign or currency
    mark right before a digit ("-5", "$5"). Dropping a separator that sits
    between two digits in the output would merge two numbers ("1  2" -> "12"),
    so that drop is blocked too.
    """
    if _protected_at(text, i):
        return True
    nxt_protected = _protected_at(text, i + 1)
    if i > 0 and _is_protected(text[i - 1]) and nxt_protected:
        return True
    if op == 3:
        return nxt_protected
    if op == 0:
        return bool(prev_out) and _is_protected(prev_out) and nxt_protected
    return False


def _levenshtein(a: str, b: str) -> int:
    """Levenshtein distance via DP with O(min(len(a), len(b))) memory."""
    if len(a) < len(b):
        a, b = b, a
    if not b:
        return len(a)
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            insertions = previous[j] + 1
            deletions = current[j - 1] + 1
            substitutions = previous[j - 1] + (0 if ca == cb else 1)
            current.append(min(insertions, deletions, substitutions))
        previous = current
    return previous[-1]

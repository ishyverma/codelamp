"""Token counting that errs on the high side for Claude."""

import math
from collections.abc import Callable

Counter = Callable[[str], int]

# Claude's tokenizer is not public, so this is measured. Across 16 samples of code in 11 file types
# (December 2026, Haiku 5.5, four of them also on Sonnet), one Claude token covered 1.84 to 2.49
# bytes. tiktoken is no better a guide: Claude counted 1.4 to 2.0 times as many tokens as it did.
BYTES_PER_TOKEN = 1.8


def count_tokens(text: str) -> int:
    """Upper estimate of how many Claude tokens the text takes."""
    return math.ceil(len(text.encode("utf-8", errors="replace")) / BYTES_PER_TOKEN)

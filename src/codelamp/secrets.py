"""Hides keys that were committed to a project, so they never reach an agent.

Only formats that are certain to be keys are matched. Guessing by variable name would also blank
out ordinary code.
"""

import re

HIDDEN = "[key hidden by codelamp]"
_KEYS = re.compile(
    r"""
    \b(?:AKIA|ASIA)[A-Z0-9]{16}\b                      # AWS
    | \bgh[pousr]_[A-Za-z0-9]{36,}                     # GitHub
    | \bgithub_pat_[A-Za-z0-9_]{50,}
    | \bglpat-[A-Za-z0-9_-]{20,}                       # GitLab
    | \bsk-(?:ant-|proj-|svcacct-)[A-Za-z0-9_-]{20,}   # Anthropic, OpenAI
    | \bsk-[A-Za-z0-9]{40,}
    | \b[sr]k_live_[A-Za-z0-9]{20,}                    # Stripe
    | \bAIza[A-Za-z0-9_-]{35}                          # Google
    | \bxox[abeoprs]-[A-Za-z0-9-]{10,}                 # Slack
    | \bnpm_[A-Za-z0-9]{36}\b
    | \bpypi-[A-Za-z0-9_-]{50,}
    | \bhf_[A-Za-z0-9]{30,}
    """,
    re.VERBOSE,
)
_PRIVATE_KEY = re.compile(
    r"(-----BEGIN [A-Z ]*PRIVATE KEY-----)(.*?)(-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)


def hide(text: str) -> str:
    """The text without keys. Every line stays where it was."""
    if "PRIVATE KEY-----" in text:
        text = _PRIVATE_KEY.sub(
            lambda m: m[1] + re.sub(r"[^\n]+", HIDDEN, m[2]) + m[3],
            text,
        )
    return _KEYS.sub(HIDDEN, text)

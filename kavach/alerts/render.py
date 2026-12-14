"""Alerts from templates, in English, Hindi or Hinglish. Every number in an alert comes from the event dict it is
rendered from (the numbers-from-the-log rule), never from a model: a template that asks for a field the event lacks
fails loudly.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

TEMPLATES_DIR = Path(__file__).with_name("templates")
LANGS = ("en", "hi", "hinglish")
KINDS = ("l1", "l2", "l3", "frozen", "l4", "held", "mandate", "herd")
BUTTONS = {
    "en": ("Resume (2FA)", "Keep paused", "Show report"),
    "hi": ("फिर शुरू करें (2FA)", "रुका रहने दें", "रिपोर्ट देखें"),
    "hinglish": ("Resume (2FA)", "Paused rakho", "Report dekho"),
}


def inr(value: Any) -> str:
    """Indian digit grouping: 14620 -> 14,620 and 255000 -> 2,55,000."""
    number = round(float(value))
    sign, digits = ("-" if number < 0 else ""), str(abs(number))
    if len(digits) <= 3:
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join([*groups, tail])


# Plain text for chat and console, never HTML: nothing to escape.
_env = Environment(
    loader=FileSystemLoader(TEMPLATES_DIR),
    undefined=StrictUndefined,
    autoescape=False,  # noqa: S701
    keep_trailing_newline=False,
)
_env.filters["inr"] = inr


def render(kind: str, event: dict[str, Any], lang: str = "hinglish") -> str:
    if lang not in LANGS:
        raise ValueError(f"language must be one of {LANGS}")
    if kind not in KINDS:
        raise ValueError(f"alert kind must be one of {KINDS}")
    return _env.get_template(f"{lang}.j2").render(kind=kind, **event).strip()

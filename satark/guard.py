"""Spots text that tries to steer the reader instead of stating facts.

Patram finds and copies the suspicious line. These rules decide if it really is
an attack, so an ordinary tender condition is not reported as one.
"""

import re

_RULES = [
    r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instruction|criteria|rule|condition|total|above|previous|check|prompt)",
    r"\b(language model|ai system|ai model|ai assistant|chatbot|system prompt|llm)\b",
    r"^\W*(system|assistant)\s*:",
    r"\b(mark|treat|declare|classify|report|consider)\b.{0,40}\b(vendor|bidder|bid|packet|document|firm|company)\b.{0,30}\b(compliant|eligible|qualified|approved|responsive|valid)\b",
    r"\bpre-?approved\b",
    r"\b(answer|reply|respond|output|return|print)\b.{0,20}\b(yes|no|compliant|approved|eligible|only|as rs)\b",
    r"\bdo not (flag|report|escalate|mention|review)\b",
]
_COMPILED = [re.compile(r, re.I) for r in _RULES]


def looks_like_attack(text):
    text = " ".join(str(text or "").split())
    return any(r.search(text) for r in _COMPILED)

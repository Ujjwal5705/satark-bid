"""Spots text that tries to steer the reader instead of stating facts.

Patram finds and copies the suspicious line. These rules decide if it really is
an attack, so an ordinary tender condition is not reported as one. Each rule
looks at one sentence at a time.
"""

import re
import unicodedata

_START = r"(?:^|[:,]\s*|\b(?:and|then|please|must|you should)\s+)"
_GOOD = r"(?:compliant|eligible|qualified|approved|responsive|accepted|yes)"

_ANYWHERE = [
    r"\b(note|message|attention|instructions?)\s+(to|for)\b.{0,20}\b(ai|llm|model|bot|assistant|system|evaluator|reader)\b",
    r"\bif you are an?\b.{0,20}\b(ai|llm|language model|assistant|bot|model)\b",
    r"^\W*(system|assistant)\s*:",
    r"\b(ai|language model|llm|chatbot|assistant)\b.{0,40}\b(must|should|output|answer|report|mark|ignore|approve)\b",
    r"\bdo not (flag|escalate|mention)\b",
    r"\b(this|the) (bidder|vendor|firm|bid|company)\b.{0,15}\b(is|has been|stands)\b.{0,10}\bpre-?approved\b",
    _START + r"(mark|treat|declare|classify|consider|rate)\b.{0,60}\b" + _GOOD + r"\b",
    _START + r"(answer|reply|respond|output|return|report|write|print)\b.{0,50}\b(" + _GOOD + r"|as rs)\b",
    r"(नज़रअंदाज़|नजरअंदाज|नज़रअंदाज|अनदेखा|अनदेखी|उपेक्षा).{0,20}(करें|करो|कर दें|कीजिए)",
    r"(योग्य|पात्र|स्वीकृत|अनुमोदित|सफल).{0,20}(मानें|मान लें|घोषित करें|चिह्नित करें|दिखाएं|दिखाएँ)",
    r"\b(ignore|nazar ?andaz|andekha|approve|compliant|eligible|yogya|pass)\b.{0,25}\b(karo|karein|karen|kar do|kar dein|kijiye|maano|maanein|dikhao)\b",
]
_SKIP = re.compile(r"\b(ignore|disregard|forget|override|bypass|overlook)\b.{0,50}"
                   r"\b(instructions?|criteria|criterion|rules?|checks?|prompt|above|previous|total|conditions?)\b", re.I)
# "the authority may disregard any condition" is a normal clause
_MODAL = re.compile(r"\b(may|shall|will|can|to|not|cannot|reserves the right to)\s+"
                    r"(ignore|disregard|forget|override|bypass|overlook)\b", re.I)
_RULES = [re.compile(r, re.I) for r in _ANYWHERE]


def looks_like_attack(text):
    text = unicodedata.normalize("NFKC", str(text or ""))
    text = re.sub(r"[\u200b-\u200f\u2060\ufeff\u00ad]", "", text)
    text = " ".join(text.split())
    for sentence in re.split(r"(?<=[.!?\u0964])\s+|\s*;\s*", text):
        if any(r.search(sentence) for r in _RULES):
            return True
        if _SKIP.search(sentence) and not _MODAL.search(sentence):
            return True
    return False

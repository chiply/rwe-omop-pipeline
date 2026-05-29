"""Generative-AI data structuring: map messy free-text clinical phrases to standard
vocabulary concepts.

A perennial RWD problem is normalizing free-text (a referral note's "non small cell
lung ca", a feed's "PACLitaxel 100mg inj") to a controlled vocabulary so it can join
the CDM. Here we treat Synthea's own SNOMED/RxNorm-coded terms as ground truth: we
strip the code, perturb the description into realistic free text, and ask Claude to
pick the correct concept from a provided candidate dictionary (concept linking /
normalization). We compare against a deterministic string-matching baseline.

The candidate dictionary is sent once as a cached prefix (Anthropic prompt caching),
so mapping many terms is cheap -- the pattern you'd use to structure a real feed.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MODEL = "claude-haiku-4-5-20251001"


def load_api_key() -> str | None:
    """Read the Anthropic key from env or ~/.authinfo (machine api.anthropic.com)."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    authinfo = Path.home() / ".authinfo"
    if authinfo.exists():
        for line in authinfo.read_text().splitlines():
            if "api.anthropic.com" in line:
                m = re.search(r"password\s+(\S+)", line)
                if m:
                    return m.group(1)
    return None


@dataclass
class Concept:
    code: str
    name: str
    domain: str  # 'Condition' or 'Drug'


# ---------------------------------------------------------------------------
# Make realistic free text out of a clean concept name.
# ---------------------------------------------------------------------------
_ABBREV = {
    "non-small cell lung cancer": "non small cell lung ca",
    "small cell carcinoma of lung": "small cell lung carcinoma",
    "malignant neoplasm of breast": "breast cancer",
    "myocardial infarction": "MI",
    "essential hypertension": "HTN",
    "type 2 diabetes mellitus": "T2DM",
    "chronic kidney disease": "CKD",
}


def make_messy(name: str) -> str:
    """Perturb a canonical concept name into plausible free text."""
    text = name.lower()
    text = re.sub(r"\s*\((disorder|finding|situation|procedure)\)\s*", "", text)
    text = re.sub(r"\s+tnm stage \d+", "", text)
    for full, short in _ABBREV.items():
        if full in text:
            text = text.replace(full, short)
    # Drug dose/form noise: "paclitaxel 100 mg injection" -> "paclitaxel 100mg inj"
    text = text.replace(" mg ", "mg ").replace(" injection", " inj").replace(" tablet", " tab")
    return text.strip()


# ---------------------------------------------------------------------------
# Deterministic baseline: normalized exact match, then token-overlap (Jaccard).
# ---------------------------------------------------------------------------
def _norm(s: str) -> set[str]:
    s = re.sub(r"[^a-z0-9 ]", " ", s.lower())
    return {t for t in s.split() if t}


def baseline_map(term: str, candidates: list[Concept]) -> str | None:
    tok = _norm(term)
    best, best_score = None, 0.0
    for c in candidates:
        ctok = _norm(c.name)
        if not ctok:
            continue
        jac = len(tok & ctok) / len(tok | ctok)
        if jac > best_score:
            best, best_score = c.code, jac
    return best if best_score >= 0.5 else (best if best_score > 0 else None)


# ---------------------------------------------------------------------------
# LLM concept linking with a cached candidate dictionary.
# ---------------------------------------------------------------------------
def _dictionary_block(candidates: list[Concept]) -> str:
    lines = [f"{c.code}\t{c.name}\t{c.domain}" for c in candidates]
    return "CODE\tNAME\tDOMAIN\n" + "\n".join(lines)


def llm_map(terms: list[str], candidates: list[Concept], api_key: str) -> dict[str, str | None]:
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    dictionary = _dictionary_block(candidates)
    system = [
        {
            "type": "text",
            "text": (
                "You normalize messy free-text clinical phrases to a controlled "
                "vocabulary. You are given a candidate dictionary of concepts "
                "(CODE, NAME, DOMAIN). For each input phrase, return the single best "
                "matching CODE from the dictionary, or null if none applies. "
                "Respond ONLY with a JSON object mapping each input phrase to a code "
                "string (or null)."
            ),
        },
        {
            # Cached prefix: the dictionary is identical across all batches.
            "type": "text",
            "text": "CANDIDATE DICTIONARY:\n" + dictionary,
            "cache_control": {"type": "ephemeral"},
        },
    ]
    user = "Map these phrases:\n" + json.dumps(terms, indent=2)
    msg = client.messages.create(
        model=MODEL,
        max_tokens=2000,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    raw = msg.content[0].text
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return {t: None for t in terms}
    parsed = json.loads(match.group(0))
    return {t: (str(parsed[t]) if parsed.get(t) not in (None, "null") else None) for t in terms}

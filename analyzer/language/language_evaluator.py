"""Check extracted clauses against an explicitly supplied language set.

Source verification, proficiency and final admission belong to the qualification gate.
"""

import re
from typing import Any, Dict, List, Optional, Set

ACCEPTED_LANGUAGE_CANONICAL = {
    "english": "English",
    "en": "English",
    "eng": "English",
    "italian": "Italian",
    "italiano": "Italian",
    "it": "Italian",
    "persian": "Persian",
    "farsi": "Persian",
    "fa": "Persian",
}

COMMON_LANGUAGE_CANONICAL = {
    "dutch": "Dutch",
    "nederlands": "Dutch",
    "german": "German",
    "deutsch": "German",
    "french": "French",
    "francais": "French",
    "français": "French",
    "spanish": "Spanish",
    "espanol": "Spanish",
    "español": "Spanish",
    "swedish": "Swedish",
    "svenska": "Swedish",
    "danish": "Danish",
    "dansk": "Danish",
    "finnish": "Finnish",
    "suomi": "Finnish",
    "norwegian": "Norwegian",
    "norsk": "Norwegian",
    "portuguese": "Portuguese",
    "português": "Portuguese",
    "russian": "Russian",
    "mandarin": "Mandarin",
    "chinese": "Chinese",
    "japanese": "Japanese",
    "arabic": "Arabic",
    "polish": "Polish",
    "polski": "Polish",
    "greek": "Greek",
    "turkish": "Turkish",
    "türkçe": "Turkish",
}


def _clean_token(token: str) -> str:
    """Removes punctuation, proficiency labels (C1, B2, native, fluent), and whitespace."""
    t = token.lower().strip()
    t = re.sub(r"\b(fluent|native|proficient|working|conversational|basic|intermediate|advanced)\b", "", t)
    t = re.sub(r"\b([a-c][1-2])\b", "", t)  # CEFR levels A1-C2
    t = re.sub(r"[^\w\s]", "", t)
    return t.strip()


def identify_language(text: str) -> Optional[str]:
    """
    Identifies a known language from a string or returns the cleaned name.
    """
    cleaned = _clean_token(text)
    if not cleaned:
        return None

    # Check accepted
    if cleaned in ACCEPTED_LANGUAGE_CANONICAL:
        return ACCEPTED_LANGUAGE_CANONICAL[cleaned]

    # Check common known
    if cleaned in COMMON_LANGUAGE_CANONICAL:
        return COMMON_LANGUAGE_CANONICAL[cleaned]

    # Search for known language words within the text
    words = cleaned.split()
    for word in words:
        if word in ACCEPTED_LANGUAGE_CANONICAL:
            return ACCEPTED_LANGUAGE_CANONICAL[word]
        if word in COMMON_LANGUAGE_CANONICAL:
            return COMMON_LANGUAGE_CANONICAL[word]

    # Only treat 1-2 word phrases as potential arbitrary language names if not generic prose
    generic_prose_words = {
        "must", "communicate", "communication", "stakeholders", "team", "global",
        "effectively", "skills", "experience", "degree", "working", "knowledge",
        "environment", "collaborative", "role", "position", "applicant"
    }
    if len(words) <= 2 and not any(w in generic_prose_words for w in words):
        return cleaned.capitalize()

    # Ambiguous prose sentence that mentions no known language
    return None


def is_accepted(lang_name: str, accepted_set: Set[str]) -> bool:
    """Checks whether a language is in the accepted set."""
    if not lang_name:
        return False
    lower = lang_name.lower()
    return lower in accepted_set or ACCEPTED_LANGUAGE_CANONICAL.get(lower, "").lower() in accepted_set


def evaluate_language_compatibility(
    required_languages: Optional[List[str]] = None,
    preferred_languages: Optional[List[str]] = None,
    accepted_languages: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Deterministically evaluates whether the job is compatible with candidate languages.
    """
    req_list = required_languages or []
    pref_list = preferred_languages or []

    # No candidate preferences are assumed when a language set is missing.
    raw_accepted = accepted_languages if accepted_languages is not None else []
    accepted_set = {a.lower().strip() for a in raw_accepted}
    # Add farsi as accepted alias
    if "persian" in accepted_set:
        accepted_set.add("farsi")

    # Rule A: No required language -> compatible
    if not req_list:
        return {
            "status": "compatible",
            "reason": "No explicit mandatory language requirements specified.",
            "required_languages": req_list,
            "preferred_languages": pref_list,
            "incompatible_languages": [],
            "language_ineligible_tag": "",
        }

    incompatible_found: List[str] = []

    for raw_req in req_list:
        if not raw_req or not isinstance(raw_req, str):
            continue

        req_clean = raw_req.strip()
        req_lower = req_clean.lower()

        # Rule E: OR requirements (e.g. "English or Dutch", "Dutch / English", "English, or Dutch")
        # If at least one option is accepted, this entire requirement clause is satisfied!
        if " or " in req_lower or " / " in req_lower or "/" in req_lower:
            # Split alternatives
            parts = re.split(r"\s+or\s+|\s*/\s*", req_clean, flags=re.IGNORECASE)
            options = [identify_language(p) for p in parts if p.strip()]
            options = [o for o in options if o]

            # If any option is accepted, requirement is satisfied!
            if any(is_accepted(opt, accepted_set) for opt in options):
                continue
            else:
                # None of the OR options are accepted
                for opt in options:
                    if opt and not is_accepted(opt, accepted_set):
                        incompatible_found.append(opt)
                continue

        # Rule F: AND requirements (e.g. "Dutch and English", "Dutch & English")
        # All parts must be accepted; any unaccepted part fails!
        if " and " in req_lower or " & " in req_lower:
            parts = re.split(r"\s+and\s+|\s*&\s*", req_clean, flags=re.IGNORECASE)
            for p in parts:
                lang = identify_language(p)
                if lang and not is_accepted(lang, accepted_set):
                    incompatible_found.append(lang)
            continue

        # Single language requirement
        lang = identify_language(req_clean)
        if lang:
            if not is_accepted(lang, accepted_set):
                incompatible_found.append(lang)
        else:
            # Ambiguous text that cannot be identified as any language is not rejected
            pass

    if incompatible_found:
        unique_incompat = sorted(list(set(incompatible_found)))
        incompat_str = ", ".join(unique_incompat)
        tag = f"{unique_incompat[0]} Required"
        return {
            "status": "incompatible",
            "reason": f"{incompat_str} is explicitly required and is not in the candidate's accepted language set.",
            "required_languages": req_list,
            "preferred_languages": pref_list,
            "incompatible_languages": unique_incompat,
            "language_ineligible_tag": tag,
        }

    # Rule B, D, G: All mandatory requirements satisfied (or unsupported languages only preferred)
    return {
        "status": "compatible",
        "reason": "All required languages match the supplied candidate profile.",
        "required_languages": req_list,
        "preferred_languages": pref_list,
        "incompatible_languages": [],
        "language_ineligible_tag": "",
    }

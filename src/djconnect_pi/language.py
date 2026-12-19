from __future__ import annotations

SUPPORTED_LANGUAGES = ("en", "nl", "de", "fr", "es")


def normalize_language(language: str) -> str:
    if not language:
        return "en"
    if language in SUPPORTED_LANGUAGES:
        return language
    normalized = language.strip().lower().replace("_", "-")
    primary = normalized.split("-", 1)[0]
    return primary if primary in SUPPORTED_LANGUAGES else "en"

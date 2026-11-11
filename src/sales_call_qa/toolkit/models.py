"""Settings shared by everything that asks Claude for something: the assessor, and a pack's
test-data writers."""

DEFAULT_MODEL = "claude-opus-5-5"
MAX_ATTEMPTS = 3  # tries at a usable answer before giving up on it


def fallback_options(model: str) -> dict:
    """If Claude declines a request, re-run it server-side on the model Anthropic
    recommends for that case. Haiku has no server-side fallback, so it gets none."""
    if model.startswith("claude-haiku"):
        return {}
    return {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}

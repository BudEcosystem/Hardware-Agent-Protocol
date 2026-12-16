"""Interpret the two top-level measurement indicators in BHMS-DEV-035."""


def measurement_quality(result: object) -> str | None:
    """None means there is no indication. Never coerce counts or strings to booleans."""
    if not isinstance(result, dict):
        return None
    quality = result.get("quality")
    if "quality" in result and quality not in ("valid", "invalid", "stale", "unknown"):
        return "malformed"
    if "valid" in result:
        valid = result["valid"]
        if not isinstance(valid, bool):
            return "malformed"
        if quality is None:
            return "valid" if valid else "invalid"
        if valid != (quality == "valid"):
            return "conflicting"
    return quality

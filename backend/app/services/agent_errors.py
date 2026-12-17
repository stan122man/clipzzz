"""Keep SDK diagnostic dumps in logs, not in the editing conversation."""


def is_active_writer_error(error: object) -> bool:
    return "already has an active writer" in str(error).lower()


def public_agent_error(error: object, provider: str = "the AI editor") -> str:
    text = str(error)
    if is_active_writer_error(error):
        return ("This AI conversation is open in another connection. Your saved clips are unchanged. "
                "Let any other AI edit finish, then try again.")
    if any(marker in text.lower() for marker in (
        "closed stdout", "stream disconnected", "request timed out", "connection reset",
        "transport channel closed", "stderr_tail=",
    )):
        return (f"The connection to {provider} was interrupted. Edits already saved are still available. "
                "Check the visual framing queue before continuing: background work may have continued separately. "
                "Do not recreate the clip; continue from its saved edit.")
    return text[:500] or "The AI task stopped before it could finish. Check the saved clip before continuing."

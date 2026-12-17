import re

from codebase_qa.models import GeneratedAnswer, RetrievedChunk

UNKNOWN = re.compile(
    r"\bI (don't|do not|cannot|can't) (know|find|determine|tell)\b"
    r"|\b(does not|doesn't|do not|don't) (contain|include|show|mention)\b"
    r"|\bnot (found|present|shown|included|available) in the (indexed|provided|given|retrieved)\b",
    re.IGNORECASE,
)
NOT_FOUND_LEAD = "I couldn't find code in this repository that answers that question."
FILES_HEADING = "**Closest files I found:**"


def closest_files(context: list[RetrievedChunk], limit: int = 3) -> list[str]:
    return list(dict.fromkeys(item.chunk.path for item in context))[:limit]


def is_unknown(answer: GeneratedAnswer) -> bool:
    return not answer.citations and bool(UNKNOWN.search(answer.answer))


def refusal_text(lead: str, files: list[str]) -> str:
    if not files:
        return lead.strip()
    return f"{lead.strip()}\n\n{FILES_HEADING} " + ", ".join(f"`{path}`" for path in files)

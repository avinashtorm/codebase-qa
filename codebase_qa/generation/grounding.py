from codebase_qa.models import Citation, RetrievedChunk

Interval = tuple[int, int]


def context_intervals(context: list[RetrievedChunk]) -> dict[str, list[Interval]]:
    spans: dict[str, list[Interval]] = {}
    for item in context:
        spans.setdefault(item.chunk.path, []).append((item.chunk.start_line, item.chunk.end_line))
    merged: dict[str, list[Interval]] = {}
    for path, intervals in spans.items():
        result: list[Interval] = []
        for start, end in sorted(intervals):
            if result and start <= result[-1][1] + 1:
                result[-1] = (result[-1][0], max(result[-1][1], end))
            else:
                result.append((start, end))
        merged[path] = result
    return merged


def is_grounded(citation: Citation, intervals: dict[str, list[Interval]]) -> bool:
    if citation.start_line < 1 or citation.end_line < citation.start_line:
        return False
    return any(
        start <= citation.start_line and citation.end_line <= end for start, end in intervals.get(citation.path, [])
    )


def validate_citations(citations: list[Citation], context: list[RetrievedChunk]) -> tuple[list[Citation], int]:
    intervals = context_intervals(context)
    valid: list[Citation] = []
    for citation in citations:
        if is_grounded(citation, intervals) and citation not in valid:
            valid.append(citation)
    return valid, len(citations) - len(valid)


def is_low_relevance(context: list[RetrievedChunk], min_score: float) -> bool:
    if not context:
        return True
    values = [item.scores["vector"] for item in context if "vector" in item.scores]
    return bool(values) and max(values) < min_score


def snippet_for(citation: Citation, context: list[RetrievedChunk]) -> str:
    lines: dict[int, str] = {}
    for item in context:
        if item.chunk.path != citation.path:
            continue
        for offset, text in enumerate(item.chunk.content.split("\n")):
            lines.setdefault(item.chunk.start_line + offset, text)
    return "\n".join(lines.get(number, "") for number in range(citation.start_line, citation.end_line + 1))

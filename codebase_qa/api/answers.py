from codebase_qa.api.answer_cache import answer_key
from codebase_qa.api.schemas import AskRequest, AskResponse
from codebase_qa.container import Container
from codebase_qa.generation.streaming import Delta
from codebase_qa.indexing.registry import RepoRecord


def cache_key(services: Container, record: RepoRecord, body: AskRequest) -> str | None:
    if not services.settings.answer_cache or body.history:
        return None
    return answer_key(record.repo_id, record.commit_sha, body.question, services.settings.answer_fingerprint)


def answer_request(
    services: Container, record: RepoRecord, body: AskRequest, on_delta: Delta | None = None
) -> AskResponse:
    key = cache_key(services, record, body)
    if key is not None and (payload := services.answer_cache.get(key)) is not None:
        response = AskResponse.model_validate(payload | {"cached": True})
        if on_delta is not None:
            on_delta(response.answer)
        return response
    result = services.pipeline(record).ask(body.question, body.turns(), on_delta)
    response = AskResponse.from_result(result, record.commit_sha)
    if key is not None and not response.degraded:
        services.answer_cache.put(key, record.repo_id, record.commit_sha, response.model_dump())
    return response

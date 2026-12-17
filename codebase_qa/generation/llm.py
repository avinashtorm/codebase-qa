from collections.abc import Iterator

from pydantic import BaseModel


class GenerationError(RuntimeError):
    pass


class QuotaExhaustedError(GenerationError):
    pass


class RateLimitedError(GenerationError):
    pass


class LLMUnavailableError(GenerationError):
    pass


class OfflineLLM:
    model = "offline"

    def complete(self, system: str, prompt: str, schema: type[BaseModel] | None = None) -> str:
        raise GenerationError("no language model is configured")

    def stream(self, system: str, prompt: str, schema: type[BaseModel] | None = None) -> Iterator[str]:
        raise GenerationError("no language model is configured")

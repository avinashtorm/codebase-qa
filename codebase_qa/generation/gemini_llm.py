import time
from collections.abc import Callable, Iterator
from typing import Any, TypeVar

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from codebase_qa.generation.llm import (
    GenerationError,
    LLMUnavailableError,
    QuotaExhaustedError,
    RateLimitedError,
)

RETRYABLE_STATUS_CODES = frozenset({429, 500, 503})


TRANSIENT_ERRORS = (httpx.HTTPError, ConnectionError, TimeoutError)
T = TypeVar("T")


def classify(exc: errors.APIError) -> GenerationError:
    message = f"language model request failed with status {exc.code}"
    if exc.code == 429:
        return RateLimitedError(message)
    if exc.code in RETRYABLE_STATUS_CODES:
        return LLMUnavailableError(message)
    return GenerationError(message)


def is_daily_quota(exc: errors.APIError) -> bool:
    return exc.code == 429 and "PerDay" in str(exc)


class GeminiLLM:
    def __init__(
        self,
        client: genai.Client,
        model: str,
        temperature: float = 0.0,
        max_attempts: int = 4,
        backoff_seconds: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client
        self.model = model
        self.temperature = temperature
        self.max_attempts = max_attempts
        self.backoff_seconds = backoff_seconds
        self.sleep = sleep

    def complete(self, system: str, prompt: str, schema: type[BaseModel] | None = None) -> str:
        config = self.config(system, schema)

        def call() -> str:
            response = self.client.models.generate_content(model=self.model, contents=prompt, config=config)
            return response.text or ""

        return self.with_retries(call)

    def stream(self, system: str, prompt: str, schema: type[BaseModel] | None = None) -> Iterator[str]:
        for chunk in self.open_stream(system, prompt, schema):
            if chunk.text:
                yield chunk.text

    def open_stream(self, system: str, prompt: str, schema: type[BaseModel] | None) -> Iterator[Any]:
        config = self.config(system, schema)

        def start() -> tuple[Iterator[Any], Any]:
            stream = self.client.models.generate_content_stream(model=self.model, contents=prompt, config=config)
            iterator = iter(stream)
            return iterator, next(iterator, None)

        iterator, first = self.with_retries(start)
        if first is not None:
            yield first
        try:
            yield from iterator
        except errors.APIError as exc:
            raise classify(exc) from exc
        except TRANSIENT_ERRORS as exc:
            raise LLMUnavailableError(f"language model stream was interrupted ({type(exc).__name__})") from exc

    def with_retries(self, call: Callable[[], T]) -> T:
        for attempt in range(1, self.max_attempts + 1):
            try:
                return call()
            except errors.APIError as exc:
                if is_daily_quota(exc):
                    raise QuotaExhaustedError(f"daily quota exhausted for {self.model}") from exc
                if exc.code not in RETRYABLE_STATUS_CODES or attempt == self.max_attempts:
                    raise classify(exc) from exc
            except TRANSIENT_ERRORS as exc:
                if attempt == self.max_attempts:
                    raise LLMUnavailableError(f"language model is unreachable ({type(exc).__name__})") from exc
            self.sleep(self.backoff_seconds * 2 ** (attempt - 1))
        raise LLMUnavailableError("language model request failed")

    def config(self, system: str, schema: type[BaseModel] | None) -> types.GenerateContentConfig:
        if schema is None:
            return types.GenerateContentConfig(system_instruction=system, temperature=self.temperature)
        return types.GenerateContentConfig(
            system_instruction=system,
            temperature=self.temperature,
            response_mime_type="application/json",
            response_schema=schema,
        )

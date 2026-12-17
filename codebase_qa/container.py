from collections.abc import Callable
from datetime import timedelta
from functools import cached_property

import httpx

from codebase_qa.api.answer_cache import AnswerCache
from codebase_qa.chunking.factory import build_chunker
from codebase_qa.config import Settings
from codebase_qa.generation.confidence import ConfidencePolicy
from codebase_qa.generation.followup import FollowUpRewriter
from codebase_qa.generation.generator import LLMGenerator
from codebase_qa.generation.guard import OutputGuard
from codebase_qa.generation.llm import OfflineLLM
from codebase_qa.indexing.access import AccessStore
from codebase_qa.indexing.indexer import Indexer
from codebase_qa.indexing.janitor import RepoJanitor
from codebase_qa.indexing.registry import RepoRecord, RepoRegistry
from codebase_qa.interfaces import LLM, Embedder, Generator, Retriever
from codebase_qa.qa import QAPipeline
from codebase_qa.retrieval.embedding_cache import CachingEmbedder, EmbeddingStore
from codebase_qa.retrieval.vector import VectorRetriever
from codebase_qa.retrieval.vector_store import ChromaStore
from codebase_qa.retrieval.weighting import DownweightingRetriever


def default_embedder(settings: Settings) -> Embedder:
    from codebase_qa.retrieval.embedder import SentenceTransformerEmbedder

    return SentenceTransformerEmbedder(settings.embedding_model)


def default_llm(settings: Settings) -> LLM:
    if not settings.gemini_api_key:
        return OfflineLLM()
    from google import genai

    from codebase_qa.generation.gemini_llm import GeminiLLM

    return GeminiLLM(genai.Client(api_key=settings.gemini_api_key), settings.gemini_model)


class Container:
    def __init__(
        self,
        settings: Settings,
        embedder_factory: Callable[[Settings], Embedder] = default_embedder,
        generator_factory: Callable[[Settings], Generator] | None = None,
        llm_factory: Callable[[Settings], LLM] = default_llm,
    ) -> None:
        self.settings = settings
        self.embedder_factory = embedder_factory
        self.generator_factory = generator_factory
        self.llm_factory = llm_factory
        self.github_transport: httpx.BaseTransport | None = None

    @cached_property
    def embedder(self) -> Embedder:
        inner = self.embedder_factory(self.settings)
        if not self.settings.embedding_cache:
            return inner
        return CachingEmbedder(inner, EmbeddingStore(self.settings.embedding_cache_path), self.settings.embedding_model)

    @cached_property
    def answer_cache(self) -> AnswerCache:
        return AnswerCache(self.settings.answer_cache_path)

    @cached_property
    def llm(self) -> LLM:
        return self.llm_factory(self.settings)

    @cached_property
    def generator(self) -> Generator:
        if self.generator_factory is not None:
            return self.generator_factory(self.settings)
        return LLMGenerator(self.llm)

    @cached_property
    def store(self) -> ChromaStore:
        return ChromaStore(self.settings.chroma_dir)

    @cached_property
    def registry(self) -> RepoRegistry:
        return RepoRegistry(self.settings.registry_path)

    @cached_property
    def indexer(self) -> Indexer:
        return Indexer(
            store=self.store,
            embedder=self.embedder,
            chunker=build_chunker(self.settings.chunker),
            registry=self.registry,
            repos_dir=self.settings.repos_dir,
            clone_timeout=self.settings.clone_timeout_seconds,
            max_repo_bytes=self.settings.max_repo_size_mb * 1024 * 1024,
            rules=self.settings.hygiene_rules,
        )

    @cached_property
    def access(self) -> AccessStore:
        return AccessStore(self.settings.access_path)

    @cached_property
    def janitor(self) -> RepoJanitor:
        return RepoJanitor(
            registry=self.registry,
            store=self.store,
            access=self.access,
            repos_dir=self.settings.repos_dir,
            ttl=timedelta(hours=self.settings.repo_ttl_hours),
            max_repos=self.settings.max_visitor_repos,
            on_delete=self.answer_cache.invalidate,
        )

    def visible_records(self, visitor: str | None) -> list[RepoRecord]:
        visible = self.access.visible(visitor)
        return [record for record in self.repo_records() if record.repo_id in visible]

    def repo_record(self, repo_id: str) -> RepoRecord | None:
        return self.registry.get(self.indexer.collection_for(repo_id))

    def repo_records(self) -> list[RepoRecord]:
        return [record for record in self.registry.list() if record.chunker == self.settings.chunker]

    def retriever(self, record: RepoRecord) -> Retriever:
        vector = VectorRetriever(self.store.collection(record.collection), self.embedder)
        rules = self.settings.hygiene_rules
        if not rules.enabled or rules.factor == 1.0:
            return vector
        return DownweightingRetriever(vector, rules)

    def pipeline(self, record: RepoRecord) -> QAPipeline:
        return QAPipeline(
            self.retriever(record),
            self.generator,
            top_k=self.settings.top_k,
            min_score=self.settings.min_vector_score,
            rewriter=FollowUpRewriter(self.llm),
            guard=OutputGuard([self.settings.gemini_api_key, self.settings.github_token, self.settings.demo_password]),
            confidence_policy=ConfidencePolicy(
                high_score=self.settings.confidence_high_score,
                low_score=self.settings.min_vector_score + self.settings.confidence_low_margin,
            ),
        )

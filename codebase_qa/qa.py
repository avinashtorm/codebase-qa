from dataclasses import dataclass, replace

from codebase_qa.generation.confidence import Confidence, ConfidencePolicy, assess
from codebase_qa.generation.fallback import DEGRADING_ERRORS, fallback_answer
from codebase_qa.generation.followup import FollowUpRewriter, Turn
from codebase_qa.generation.grounding import is_low_relevance, validate_citations
from codebase_qa.generation.guard import GuardedDeltas, OutputGuard
from codebase_qa.generation.refusal import NOT_FOUND_LEAD, closest_files, is_unknown, refusal_text
from codebase_qa.generation.streaming import Delta
from codebase_qa.interfaces import Generator, Retriever, StreamingGenerator
from codebase_qa.models import GeneratedAnswer, RetrievedChunk


@dataclass(frozen=True)
class AskResult:
    answer: GeneratedAnswer
    context: list[RetrievedChunk]
    confidence: Confidence = Confidence("low")
    refused: bool = False
    degraded: str = ""
    question: str = ""


class QAPipeline:
    def __init__(
        self,
        retriever: Retriever,
        generator: Generator,
        top_k: int = 8,
        min_score: float = 0.0,
        rewriter: FollowUpRewriter | None = None,
        confidence_policy: ConfidencePolicy | None = None,
        guard: OutputGuard | None = None,
    ) -> None:
        self.retriever = retriever
        self.generator = generator
        self.top_k = top_k
        self.min_score = min_score
        self.rewriter = rewriter
        self.confidence_policy = confidence_policy or ConfidencePolicy()
        self.guard = guard

    def standalone(self, question: str, history: list[Turn] | None) -> str:
        if self.rewriter is None or not history:
            return question
        return self.rewriter.rewrite(question, history)

    def ask(self, question: str, history: list[Turn] | None = None, on_delta: Delta | None = None) -> AskResult:
        query = self.standalone(question, history)
        return self.answer(query, self.retriever.retrieve(query, self.top_k), on_delta)

    def answer(self, question: str, context: list[RetrievedChunk], on_delta: Delta | None = None) -> AskResult:
        guard = self.guard
        streamed = GuardedDeltas(on_delta, guard) if on_delta is not None and guard is not None else on_delta
        result = self.respond(question, context, streamed)
        if isinstance(streamed, GuardedDeltas):
            streamed.flush()
        if guard is not None:
            result = replace(result, answer=guard.check(result.answer))
        if result.degraded:
            return replace(result, question=question)
        level = assess(result.answer, result.context, result.refused, self.confidence_policy)
        return replace(result, question=question, confidence=level)

    def respond(self, question: str, context: list[RetrievedChunk], on_delta: Delta | None) -> AskResult:
        if is_low_relevance(context, self.min_score):
            return self.refuse(NOT_FOUND_LEAD, context, used_llm=False)
        try:
            generated = self.generate(question, context, on_delta)
        except DEGRADING_ERRORS as exc:
            confidence = Confidence("low", ["the AI model was not available; showing the best search matches"])
            return AskResult(fallback_answer(exc, context), context, confidence, degraded=type(exc).__name__)
        valid, invalid = validate_citations(generated.citations, context)
        grounded = replace(generated, citations=valid, invalid_citations=invalid)
        if is_unknown(grounded):
            return self.refuse(grounded.answer, context, invalid)
        return AskResult(grounded, context)

    def generate(self, question: str, context: list[RetrievedChunk], on_delta: Delta | None) -> GeneratedAnswer:
        generator = self.generator
        if on_delta is not None and isinstance(generator, StreamingGenerator):
            return generator.generate_stream(question, context, on_delta)
        return generator.generate(question, context)

    def refuse(
        self, lead: str, context: list[RetrievedChunk], invalid_citations: int = 0, used_llm: bool = True
    ) -> AskResult:
        answer = GeneratedAnswer(
            answer=refusal_text(lead, closest_files(context)),
            citations=[],
            used_llm=used_llm,
            invalid_citations=invalid_citations,
        )
        return AskResult(answer, context, refused=True)

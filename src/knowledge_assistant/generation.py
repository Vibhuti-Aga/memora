from __future__ import annotations

import json
import threading
from typing import Annotated, Any, TypedDict
from uuid import UUID

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, RemoveMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel, ConfigDict, Field
from langgraph.checkpoint.postgres import PostgresSaver

from knowledge_assistant.llm import structured_chat
from knowledge_assistant.config import PROJECT_ROOT, Settings
from knowledge_assistant.critique import CritiqueService
from knowledge_assistant.database import postgres_connection
from knowledge_assistant.llm_errors import invoke_with_retry
from knowledge_assistant.retrieval import RetrievalFilters, RetrievedChunk


class GeneratedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1)
    citations: list[int] = Field(default_factory=list)


class Citation(BaseModel):
    chunk_id: UUID
    document_id: UUID
    title: str
    original_filename: str
    page: int | None
    heading: str | None
    text: str
    metadata: dict[str, Any]


class ChatResult(BaseModel):
    answer: str
    citations: list[Citation]
    critique_trace: list[dict[str, Any]]
    insufficient_context: bool
    thread_id: str


class GenerationState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    question: str
    memory_brief: str
    chunks: list[RetrievedChunk]
    answer: GeneratedAnswer


_CHECKPOINT_SCHEMAS: set[tuple[str, str]] = set()
_CHECKPOINT_SETUP_LOCK = threading.Lock()


class ChatService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.critique = CritiqueService(settings)
        self.chat = self._make_chat_model()
        graph = StateGraph(GenerationState)
        graph.add_node("generate", self._generate)
        graph.add_edge(START, "generate")
        graph.add_edge("generate", END)
        self.graph = graph

    def _make_chat_model(self):
        settings = self.settings
        if settings.llm_provider == "groq" and settings.generation_api_key:
            settings = settings.model_copy(update={"groq_api_key": settings.generation_api_key})
        return structured_chat(settings, GeneratedAnswer)

    def _memory_brief(self, chunks) -> str:
        return json.dumps([{"source": i, "hints": c.metadata["memory_hints"]}
                           for i, c in enumerate(chunks) if c.metadata.get("memory_hints")],
                          ensure_ascii=False)

    def _generate(self, state: GenerationState) -> dict[str, Any]:
        context = [
            {"number": index, "chunk_id": str(chunk.chunk_id), "title": chunk.title,
             "page": chunk.page, "heading": chunk.heading, "text": chunk.text, "narrator": chunk.metadata.get("narrator")}
            for index, chunk in enumerate(state["chunks"])
        ]
        previous_turns = []
        for message in state.get("messages", [])[:-1][-12:]:
            role = "assistant" if message.type == "ai" else "user" if message.type == "human" else None
            if role and isinstance(message.content, str):
                previous_turns.append({"role": role, "content": message.content[:4000]})
        prompt = (PROJECT_ROOT / "prompts" / "generate_answer.txt").read_text(encoding="utf-8").format(
            memory_brief=state["memory_brief"], question=state["question"],
            context=json.dumps(context, ensure_ascii=False),
            history=json.dumps(previous_turns, ensure_ascii=False),
        )
        answer = invoke_with_retry(
            "Answer generation",
            lambda: GeneratedAnswer.model_validate(self.chat.invoke(prompt)),
            self.settings.llm_retry_count,
            fail_fast_on_quota=True,
        )
        messages = state.get("messages", [])
        removals = [RemoveMessage(id=message.id) for message in messages[:-11] if message.id]
        return {
            "answer": answer,
            "messages": [*removals, AIMessage(content=answer.answer)],
        }

    def _checkpointed_workflow(self, connection):
        connection.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.settings.checkpoint_schema}"')
        connection.commit()
        connection.execute(f'SET search_path TO "{self.settings.checkpoint_schema}"')
        connection.commit()
        connection.autocommit = True
        checkpointer = PostgresSaver(connection)
        checkpoint_key = (self.settings.database_url, self.settings.checkpoint_schema)
        with _CHECKPOINT_SETUP_LOCK:
            if checkpoint_key not in _CHECKPOINT_SCHEMAS:
                checkpointer.setup()
                _CHECKPOINT_SCHEMAS.add(checkpoint_key)
        return self.graph.compile(checkpointer=checkpointer)

    def conversation_messages(self, thread_id: str) -> list[dict[str, str]]:
        with postgres_connection(self.settings) as connection:
            try:
                workflow = self._checkpointed_workflow(connection)
                state = workflow.get_state(config={"configurable": {"thread_id": thread_id}})
                return [
                    {"role": "assistant" if message.type == "ai" else "user",
                     "content": message.content}
                    for message in state.values.get("messages", [])
                    if message.type in {"human", "ai"} and isinstance(message.content, str)
                ]
            finally:
                connection.execute("RESET search_path")
                connection.autocommit = False

    def chat_once(self, question: str, filters: RetrievalFilters | None, thread_id: str) -> ChatResult:
        critique = self.critique.run(question, filters)
        with postgres_connection(self.settings) as connection:
            try:
                workflow = self._checkpointed_workflow(connection)
                state = workflow.invoke(
                    {
                        "messages": [HumanMessage(content=question)],
                        "question": question,
                        "memory_brief": self._memory_brief(critique.chunks),
                        "chunks": critique.chunks,
                    },
                    config={"configurable": {"thread_id": thread_id}},
                )
            finally:
                connection.execute("RESET search_path")
                connection.autocommit = False
        generated = state["answer"]
        citation_indices = sorted({index for index in generated.citations if 0 <= index < len(critique.chunks)})
        citations = [
            Citation(
                chunk_id=critique.chunks[index].chunk_id,
                document_id=critique.chunks[index].document_id,
                title=critique.chunks[index].title,
                original_filename=critique.chunks[index].original_filename,
                page=critique.chunks[index].page,
                heading=critique.chunks[index].heading,
                text=critique.chunks[index].text,
                metadata=critique.chunks[index].metadata,
            )
            for index in citation_indices
        ]
        return ChatResult(
            answer=generated.answer,
            citations=citations,
            critique_trace=critique.critique_trace,
            insufficient_context=critique.insufficient_context,
            thread_id=thread_id,
        )

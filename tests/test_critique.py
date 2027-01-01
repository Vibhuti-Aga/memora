import unittest
from types import SimpleNamespace
from uuid import uuid4

from knowledge_assistant.config import Settings
from knowledge_assistant.services.critique import CritiqueService, ContextCritique
from knowledge_assistant.schemas.retrieval import RetrievalFilters, RetrievalResponse, RetrievedChunk


class CritiqueUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = CritiqueService.__new__(CritiqueService)
        self.service.settings = Settings()

    def test_similarity_gate_drops_below_threshold_and_checks_count_and_aggregate(self) -> None:
        self.service.settings = Settings(MINIMUM_CHUNK_COUNT=2)
        first = SimpleNamespace(chunk_id=uuid4())
        second = SimpleNamespace(chunk_id=uuid4())
        survivors, stats, passed = self.service._apply_similarity_gate(
            [first, second], {first.chunk_id: 0.91, second.chunk_id: 0.2}
        )
        self.assertEqual(survivors, [first])
        self.assertEqual(stats["survivor_count"], 1)
        self.assertFalse(passed)

    def test_single_matching_chunk_passes(self):
        self.service.settings = Settings(MINIMUM_CHUNK_COUNT=1, SIMILARITY_CHUNK_THRESHOLD=0.5,
                                         SIMILARITY_AGGREGATE_THRESHOLD=0.5)
        chunk = SimpleNamespace(chunk_id=uuid4())
        self.assertTrue(self.service._apply_similarity_gate([chunk], {chunk.chunk_id: 0.60355})[2])

    def test_critique_routes_to_retrieve_then_stops_at_iteration_cap(self) -> None:
        self.service.settings = SimpleNamespace(critique_max_iterations=3)
        state = {"gate_passed": False, "critique": ContextCritique(sufficient=False), "iteration": 1}
        self.assertEqual(self.service._route(state), "retrieve")
        state["iteration"] = 3
        self.assertEqual(self.service._route(state), "done")

    def test_sufficient_context_stops_early(self) -> None:
        self.service.settings = SimpleNamespace(critique_max_iterations=3)
        state = {"gate_passed": True, "critique": ContextCritique(sufficient=True), "iteration": 1}
        self.assertEqual(self.service._route(state), "done")

    def _workflow_service(self, critiques: list[ContextCritique], gate_passes: list[bool], maximum: int) -> tuple[CritiqueService, list[int]]:
        service = CritiqueService.__new__(CritiqueService)
        service.settings = SimpleNamespace(
            critique_max_iterations=maximum,
            langgraph_recursion_limit=20,
            llm_retry_count=1, rerank_top_n=5,
        )
        service.chat = SimpleNamespace(invoke=lambda _prompt: critiques.pop(0))
        calls = [0]

        chunk_id = uuid4()

        def retrieve(state):
            calls[0] += 1
            chunk = RetrievedChunk(
                chunk_id=chunk_id, document_id=uuid4(), title="Fixture", doc_type="test",
                original_filename="fixture.txt", page=None, heading=None, text="Evidence text",
                metadata={},
                provenance=["semantic"], semantic_score=0.9, query_similarity_score=0.9, lexical_score=None,
                rrf_score=0.01, rerank_score=1.0,
            )
            return {"retrieval": RetrievalResponse(query=state["query"], results=[chunk], branch_counts={"semantic": 1})}

        def gate(_state):
            passed = gate_passes.pop(0)
            return {"survivors": [], "similarity_stats": {"survivor_count": int(passed)}, "gate_passed": passed}

        service._retrieve = retrieve
        service._gate = gate
        service.workflow = service._compile_workflow()
        return service, calls

    def test_failed_context_retrieves_again_and_then_stops_on_sufficient_answer(self) -> None:
        service, calls = self._workflow_service(
            [ContextCritique(sufficient=False), ContextCritique(sufficient=True)], [False, True], 3
        )
        result = service.run("question")
        self.assertEqual(calls[0], 2)
        self.assertFalse(result.insufficient_context)
        self.assertEqual(len(result.critique_trace), 2)

    def test_failed_context_stops_at_iteration_cap_as_insufficient(self) -> None:
        service, calls = self._workflow_service(
            [ContextCritique(sufficient=False), ContextCritique(sufficient=False)], [False, False], 2
        )
        result = service.run("question")
        self.assertEqual(calls[0], 2)
        self.assertTrue(result.insufficient_context)
        self.assertEqual(len(result.critique_trace), 2)

    def test_partial_source_survives_failed_gate_and_later_miss(self):
        service, _ = self._workflow_service([
            ContextCritique(sufficient=False, supporting_indices=[0, 0, -1, 12],
                            reformulated_query="parents"),
            ContextCritique(sufficient=False),
        ], [False, False], 2)
        result = service.run("Who is in my family?")
        self.assertTrue(result.insufficient_context)
        self.assertEqual([c.text for c in result.chunks], ["Evidence text"])
        self.assertEqual([step["partial_source_count"] for step in result.critique_trace], [1, 1])

    def test_repeated_evidence_stops_with_partial_answer(self):
        service, calls = self._workflow_service(
            [ContextCritique(sufficient=False, supporting_indices=[0]) for _ in range(2)],
            [False, False], 3)
        result = service.run("family")
        self.assertEqual(calls[0], 2)
        self.assertTrue(result.insufficient_context)
        self.assertEqual(len(result.chunks), 1)
        self.assertEqual(result.critique_trace[-1]["stop_reason"], "repeated_evidence")

    def test_unrelated_candidates_are_excluded(self):
        service, _ = self._workflow_service([ContextCritique(sufficient=False)], [False], 1)
        self.assertEqual(service.run("Who is in my family?").chunks, [])

    def test_date_range_filters_reject_inverted_values(self) -> None:
        with self.assertRaises(ValueError):
            RetrievalFilters(date_from="2025-01-01", date_to="2024-01-01")


if __name__ == "__main__":
    unittest.main()

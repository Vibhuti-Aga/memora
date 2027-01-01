import unittest
from datetime import date
from uuid import uuid4

from knowledge_assistant.config import Settings
from knowledge_assistant.schemas.retrieval import RetrievalFilters
from knowledge_assistant.services.retrieval import Candidate, RetrievalService


class RetrievalUnitTests(unittest.TestCase):
    def test_filter_values_are_bound_and_all_supported_fields_are_applied(self) -> None:
        service = RetrievalService.__new__(RetrievalService)
        service.schema = "knowledge"
        filters = RetrievalFilters(
            doc_types=["notes"],
            tags=["work", "personal"],
            date_from=date(2024, 1, 1),
            date_to=date(2024, 12, 31),
            document_ids=[uuid4()],
        )
        where, params = service._filter_sql(filters)
        self.assertIn("d.doc_type = ANY(%s::text[])", where)
        self.assertIn("d.metadata->'tags'", where)
        self.assertIn("document_date", where)
        self.assertIn("d.id = ANY(%s::uuid[])", where)
        self.assertEqual(len(params), 5)
        self.assertEqual(params[0], ["notes"])
        self.assertEqual(params[1], ["work", "personal"])

    def test_invalid_date_range_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            RetrievalFilters(date_from=date(2025, 1, 1), date_to=date(2024, 1, 1))

    def test_rrf_fusion_preserves_each_branch_and_combines_duplicate_ids(self) -> None:
        service = RetrievalService.__new__(RetrievalService)
        service.settings = Settings()
        chunk_id = uuid4()
        base = Candidate(
            chunk_id=chunk_id,
            document_id=uuid4(),
            title="Fixture",
            doc_type="test",
            original_filename="fixture.txt",
            page=None,
            heading=None,
            text="fixture content",
            semantic_score=0.7,
        )
        lexical = Candidate(
            chunk_id=chunk_id,
            document_id=base.document_id,
            title=base.title,
            doc_type=base.doc_type,
            original_filename=base.original_filename,
            page=None,
            heading=None,
            text=base.text,
            lexical_score=0.4,
        )
        fused = service._fuse({"semantic": [base], "lexical": [lexical]})[chunk_id]
        self.assertEqual(fused.provenance, ["semantic", "lexical"])
        self.assertEqual(fused.semantic_score, 0.7)
        self.assertEqual(fused.lexical_score, 0.4)
        self.assertAlmostEqual(fused.rrf_score, 2 / (service.settings.rrf_constant + 1))


if __name__ == "__main__":
    unittest.main()

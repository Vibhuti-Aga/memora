import hashlib
import unittest
from unittest.mock import patch
from uuid import uuid4

from knowledge_assistant.config import Settings
from knowledge_assistant.database import close_connection_pools, postgres_connection
from knowledge_assistant.services.extraction import ExtractionResult, EntityFact, RelationFact
from knowledge_assistant.services.graph_sync import DocumentGraphSyncService
from knowledge_assistant.services.identity import narrator_for, resolve_facts
from knowledge_assistant.services.ingestion import PreparedChunk, persist_document
from knowledge_assistant.services.memory import MemoryConsolidation, MemoryOperation
from knowledge_assistant.schemas.retrieval import RetrievalFilters
from knowledge_assistant.services.retrieval import RetrievalService


class IdentityTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        close_connection_pools()

    @patch("knowledge_assistant.services.graph_sync.workspace_ontology")
    def test_review_checks_resolved_endpoints(self, ontology):
        service = DocumentGraphSyncService.__new__(DocumentGraphSyncService)
        service.settings = Settings()
        fact = RelationFact(source="@narrator", target="Microsoft", relation_type="WORKS_FOR",
                            relation_description="employer", evidence_chunk_id="1",
                            quote="I work for Microsoft", temporal_status="current")
        entities = [EntityFact(canonical_name=name, type=kind, evidence_chunk_id="1")
                    for name, kind in [("Nina", "Person"), ("Microsoft", "Organization")]]
        chunk = {"chunk_id": "1", "text": "My name is Nina. I work for Microsoft."}
        state = {"narrator": "Nina", "chunks": [chunk], "prompt_context": "fixture", "ontology": ontology,
                 "extractions": [ExtractionResult(entities=entities, relations=[fact])]}
        with patch.object(service, "_extract", return_value=ExtractionResult(entities=[], relations=[])) as extra:
            self.assertEqual(service._review(state)["extraction"].relations[0].source, "Nina")
            extra.assert_not_called()
            chunk["text"] += " My brother is Rahul."
            self.assertEqual(service._review(state)["reviewed"], 1)
            self.assertIn('"check_names": ["Rahul"]', extra.call_args.args[0])
            state["extractions"][0].entities.append(EntityFact(canonical_name="Rahul", type="Person",
                                                           evidence_chunk_id="1"))
            self.assertEqual(service._review(state)["reviewed"], 1)
            self.assertIn('"isolated": ["rahul"]', extra.call_args.args[0])
            self.assertEqual(extra.call_count, 2)

    def test_ambiguous_identity(self):
        chunks = [{"text": "My name is Nina Rao."}, {"text": "My name is Priya."}]
        self.assertIsNone(narrator_for(chunks))
        with self.assertRaises(ValueError):
            narrator_for(chunks, "Nina Rao")
        self.assertEqual(narrator_for(chunks[:1]), "Nina Rao")
        self.assertIsNone(narrator_for([{"text": "My father is Rajesh."}]))

    def test_occupation_is_not_a_name(self):
        self.assertIsNone(narrator_for([{"text": "I am a software engineer."}]))
        self.assertEqual(narrator_for([{"text": "My name is Nina Rao."}]), "Nina Rao")

    def test_no_invented_speaker(self):
        fact = RelationFact(source="@narrator", target="ABC", relation_type="WORKS_FOR",
                            relation_description="employer", evidence_chunk_id="1",
                            quote="I work for ABC", temporal_status="current")
        result = ExtractionResult(entities=[], relations=[fact])
        chunks = [{"chunk_id": "1", "text": fact.quote}]
        self.assertFalse(resolve_facts(result, chunks, None).relations)
        self.assertFalse(resolve_facts(result, [], "Nina").relations)
        self.assertEqual(resolve_facts(result, chunks, "Nina").relations[0].source, "Nina")

    def test_sync_memory_and_filtered_retrieval(self):
        settings = Settings()
        schema = settings.postgres_schema
        service = DocumentGraphSyncService(settings)
        service.verifier = unittest.mock.Mock(invoke=lambda prompt: {})
        suffix = uuid4().hex
        name = "Fixture " + "".join(chr(97 + int(ch, 16)) for ch in suffix[:12])
        company = "Demo" + suffix
        text = f"I work for {company}."
        doc, _ = persist_document(settings, title="Identity test", doc_type="test_fixture",
            original_filename="identity.txt", content_hash=hashlib.sha256(text.encode()).hexdigest(),
            tags=[], document_date=None,
            chunks=[PreparedChunk(0, text, None, None, 5, [0.1] * settings.embedding_dimension)])
        try:
            _, chunks = service._load_document(doc)
            cid = chunks[0]["chunk_id"]
            org = EntityFact(canonical_name=company, type="Organization", evidence_chunk_id=cid)
            fact = RelationFact(source="@narrator", target=company, relation_type="WORKS_FOR",
                                relation_description="employer", evidence_chunk_id=cid,
                                quote=text, temporal_status="current")
            service._extract = lambda prompt, ontology, existing: ExtractionResult(
                entities=[org], relations=[fact] if "Review only" in prompt else [])
            operation = MemoryOperation(action="add", content=f"{name} works for {company}",
                                        category="personal_fact", source_chunk_ids=[cid])
            with patch("knowledge_assistant.services.memory.structured_chat") as chat:
                chat.return_value.invoke.return_value = MemoryConsolidation(operations=[operation])
                stats = service.sync_document(doc, name)
                self.assertEqual(stats["relations_kept"], 1)
                self.assertEqual(stats["memory_added"], 1)
                self.assertEqual(service.sync_document(doc)["memory_added"], 0)
                with patch.object(service, "_load_document", return_value=(
                        {"metadata": {}}, [{"chunk_id": "new", "text": "I study history."}])):
                    context = service._prepare({"document_id": "new", "narrator": name})
                    self.assertIn(operation.content, context["prompt_context"])
                    self.assertIn("WORKS_FOR", context["prompt_context"])
                    other = service._prepare({"document_id": "new", "narrator": "Different Person"})
                    self.assertNotIn(company, other["prompt_context"])
            retriever = RetrievalService.__new__(RetrievalService)
            retriever.settings, retriever.schema = settings, schema
            found = retriever._memory_candidates(company, RetrievalFilters(document_ids=[doc]))
            self.assertEqual(len(found), 1)
            retriever._attach_memories(found)
            self.assertEqual(found[0].metadata["memory_hints"], [operation.content])
            self.assertFalse(retriever._memory_candidates(company, RetrievalFilters(document_ids=[uuid4()])))
        finally:
            service.delete_graph_document(doc)
            with postgres_connection(settings) as conn:
                conn.execute(f'DELETE FROM "{schema}".memory_items WHERE %s=ANY(source_chunk_ids)', (cid,))
                conn.execute(f'DELETE FROM "{schema}".documents WHERE id=%s', (doc,))

import hashlib
import unittest
from uuid import uuid4

from knowledge_assistant.config import Settings
from knowledge_assistant.database import close_connection_pools, postgres_connection
from knowledge_assistant.services.extraction import ExtractionResult
from knowledge_assistant.services.graph_sync import DocumentGraphSyncService
from knowledge_assistant.services.ingestion import PreparedChunk, persist_document
from pgvector.psycopg import register_vector


class GraphSyncIntegrationTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        close_connection_pools()

    def test_runtime_relation_type_is_written_with_parameterized_cypher(self) -> None:
        settings = Settings()
        service = DocumentGraphSyncService(settings)
        test_suffix = uuid4().hex
        document_id = f"graph-sync-relation-fixture-{test_suffix}"
        chunk_id = f"graph-sync-relation-chunk-{test_suffix}"
        source_id = f"graph-sync-relation-source-{test_suffix}"
        target_id = f"graph-sync-relation-target-{test_suffix}"
        relation_type = "RUNTIME_TEST_RELATION"
        state = {
            "document": {"doc_id": document_id, "title": "Graph relation fixture", "doc_type": "test_fixture"},
            "chunks": [{"chunk_id": chunk_id, "vector_id": chunk_id, "doc_id": document_id}],
            "entities": [
                {"entity_id": source_id, "canonical_name": "Fixture Source", "type": "Concept"},
                {"entity_id": target_id, "canonical_name": "Fixture Target", "type": "Concept"},
            ],
            "mentions": [{"chunk_id": chunk_id, "entity_id": source_id}, {"chunk_id": chunk_id, "entity_id": target_id}],
            "relations": [
                {
                    "source_entity_id": source_id,
                    "target_entity_id": target_id,
                    "relation_type": relation_type,
                    "evidence_chunk_id": chunk_id,
                    "quote": "Fixture Source informs Fixture Target.",
                }
            ],
            "stats": {},
        }
        try:
            service._write_graph_node(state)
            result = service.graph.query(
                "MATCH (:Entity {entity_id: $source_id})-[relation:RUNTIME_TEST_RELATION "
                "{evidence_chunk_id: $chunk_id}]->(:Entity {entity_id: $target_id}) "
                "RETURN type(relation) AS relation_type",
                {"source_id": source_id, "target_id": target_id, "chunk_id": chunk_id},
            )
            self.assertEqual(result[0]["relation_type"], relation_type)
            name = "Named project " + test_suffix
            state["entities"][1]["canonical_name"] = name
            state["entity_aliases"] = [{"entity_id": target_id, "mention": "Fixture Target",
                "canonical_name": name, "type": "Concept", "chunk_id": chunk_id, "quote": name}]
            state["relations"] = []
            service._write_graph_node(state)
            result = service.graph.query(
                "MATCH (:Entity {entity_id:$src})-[:RUNTIME_TEST_RELATION]->(e:Entity {entity_id:$dst}) "
                "RETURN e.canonical_name AS name, e.previous_name AS previous",
                {"src": source_id, "dst": target_id})
            self.assertEqual(result, [{"name": name, "previous": "Fixture Target"}])
        finally:
            service.delete_graph_document(document_id)

    def test_failed_sync_can_retry_and_sync_real_stores(self) -> None:
        settings = Settings()
        unique_content = str(uuid4())
        document_id, duplicate = persist_document(
            settings,
            title="Graph sync retry fixture",
            doc_type="test_fixture",
            original_filename="graph-sync-retry-fixture.txt",
            content_hash=hashlib.sha256(unique_content.encode()).hexdigest(),
            tags=[],
            document_date=None,
            chunks=[],
        )
        self.assertFalse(duplicate)
        service = DocumentGraphSyncService(settings)
        from unittest.mock import patch
        mock = patch("knowledge_assistant.services.graph_sync.MemoryService.consolidate", return_value={"added": 0})
        consolidate = mock.start()
        self.addCleanup(mock.stop)
        service.verifier = unittest.mock.Mock(invoke=lambda prompt: {})
        service._extract = lambda text, ontology, existing: ExtractionResult(entities=[], relations=[])
        try:
            with self.assertRaisesRegex(ValueError, "no chunks"):
                service.sync_document(document_id)
            self.assertEqual(self._status(settings, document_id), "failed")
            with postgres_connection(settings) as connection:
                register_vector(connection)
                connection.execute(
                    f"""INSERT INTO \"{settings.postgres_schema}\".chunks
                        (id, document_id, ordinal, text, page, heading, token_count, embedding)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (uuid4(), document_id, 0, "retry fixture text", None, None, 3, [0.0] * settings.embedding_dimension),
                )
            result = service.sync_document(document_id)
            consolidate.assert_called_once()
            self.assertEqual(self._status(settings, document_id), "synced")
            self.assertEqual(result["chunks_processed"], 1)
            self.assertEqual(result["relations_kept"], 0)
        finally:
            service.delete_graph_document(document_id)
            with postgres_connection(settings) as connection:
                connection.execute(f'DELETE FROM "{settings.postgres_schema}".documents WHERE id = %s', (document_id,))

    @staticmethod
    def _status(settings: Settings, document_id: str) -> str:
        with postgres_connection(settings) as connection:
            row = connection.execute(
                f'SELECT graph_sync_status FROM "{settings.postgres_schema}".documents WHERE id = %s',
                (document_id,),
            ).fetchone()
        if row is None:
            raise LookupError(f"Test document {document_id} disappeared")
        return row[0]


if __name__ == "__main__":
    unittest.main()

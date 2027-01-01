import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from knowledge_assistant.services import extraction


class RelationOntologyTests(unittest.TestCase):
    def test_clear_tense_markers_skip_review_and_target_disambiguates_combined_quote(self) -> None:
        self.assertEqual(extraction.classify_temporal_status("I am currently working on a project", "uncertain"), "current")
        self.assertEqual(extraction.classify_temporal_status("Earlier I had done an internship", "uncertain"), "historical")
        self.assertEqual(extraction.classify_temporal_status("After this I will work on agentic AI", "uncertain"), "future")
        combined = (
            "I am currently working on a project including RAG, earlier I had done an internship, "
            "after this I will work on agentic AI"
        )
        self.assertEqual(extraction.classify_temporal_status(combined, "uncertain", "RAG"), "current")
        self.assertEqual(extraction.classify_temporal_status(combined, "uncertain", "agentic AI"), "future")
        self.assertEqual(
            extraction.classify_temporal_status(
                "I am currently in year four, earlier I had done an internship and studied ML and DL before GenAI",
                "uncertain", "ML and DL",
            ),
            "historical",
        )
        self.assertEqual(
            extraction.classify_temporal_status("I might switch jobs but have not decided", "current", "jobs"),
            "uncertain",
        )

    def test_relation_names_are_normalized_to_safe_tokens(self) -> None:
        self.assertEqual(extraction.normalize_relation_name("Authored by"), "AUTHORED_BY")
        with self.assertRaises(ValueError):
            extraction.normalize_relation_name("9 unsafe")

    def test_entity_identity_is_casefolded_and_space_normalized(self) -> None:
        self.assertEqual(
            extraction.normalize_entity_identity("  Meera   Shah ", "Person"),
            ("meera shah", "person"),
        )

    def test_new_relation_is_persisted_and_existing_name_is_reused(self) -> None:
        ontology_data = {
            "entity_types": ["Person"],
            "relation_types": ["WORKS_FOR"],
            "relation_descriptions": {"WORKS_FOR": "Employment or formal affiliation."},
            "memory_categories": ["personal_fact"],
        }
        with tempfile.TemporaryDirectory() as directory:
            ontology_path = Path(directory) / "ontology.yaml"
            import yaml

            ontology_path.write_text(yaml.safe_dump(ontology_data), encoding="utf-8")
            with patch.object(extraction, "ONTOLOGY_PATH", ontology_path):
                relation, added = extraction.register_relation_type("authored by", "Creates or writes a work.")
                self.assertEqual((relation, added), ("AUTHORED_BY", True))
                self.assertIn("AUTHORED_BY", extraction.load_ontology().relation_types)
                relation, added = extraction.register_relation_type("AUTHORED_BY", "A different description.")
                self.assertEqual((relation, added), ("AUTHORED_BY", False))


if __name__ == "__main__":
    unittest.main()

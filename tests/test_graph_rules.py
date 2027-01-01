import unittest
from unittest.mock import Mock
from knowledge_assistant.services.extraction import EntityFact, ExtractionResult, RelationFact, requires_review, shares_proposed_change, load_ontology
from knowledge_assistant.services.graph_sync import DocumentGraphSyncService


class GraphRuleTests(unittest.TestCase):
    def setUp(self):
        self.first = ExtractionResult(entities=[
            EntityFact(canonical_name="my brother", type="Person", evidence_chunk_id="c")
        ], relations=[RelationFact(source="riya", target="my brother", relation_type="HAS_BROTHER",
            relation_description="Sibling", quote="my brother", evidence_chunk_id="c", temporal_status="current")])

    def test_changed_values_and_qualified_claims_require_review(self):
        fact = self.first.relations[0]
        for operation in ("UPDATE", "CORRECT", "INVALIDATE", "CONFLICT"):
            self.assertTrue(requires_review(fact.model_copy(update={"operation": operation})))
        for kind in ("negation", "conditional", "reported", "hypothetical"):
            self.assertTrue(requires_review(fact.model_copy(update={"assertion_type": kind})))
        self.assertFalse(requires_review(fact.model_copy(update={"operation": "CONFIRM"})))

    def test_change_covers_alternate_predicate_only_with_same_evidence(self):
        change = self.first.relations[0].model_copy(update=dict(source="Atlas", target="June",
            quote="The Atlas launch was moved from March to June.", operation="UPDATE"))
        alternative = change.model_copy(update=dict(source="Atlas launch", relation_type="MOVED_TO", operation="ADD"))
        self.assertTrue(shares_proposed_change(alternative, [change]))
        self.assertFalse(shares_proposed_change(self.first.relations[0], [change]))

    def test_model_can_refine_only_supplied_id_with_evidence(self):
        service = DocumentGraphSyncService.__new__(DocumentGraphSyncService)
        service.verifier = Mock()
        text = "Our project is called Atlas."
        proposal = dict(mention="Our project", canonical_name="Atlas", entity_type="Project",
                        evidence_quote=text, confidence=0.98, refine_entity_id="ref01")
        state = dict(extraction=ExtractionResult(entities=[], relations=[]), narrator=None,
                     existing_entities=[dict(entity_id="ref01", canonical_name="Unnamed project", type="Project")],
                     ontology=load_ontology(), prompt_context="fixture", chunks=[dict(chunk_id="c", text=text)])
        for override, valid in [({}, True), ({"confidence": 0.3}, False),
                                ({"refine_entity_id": "outside"}, False), ({"canonical_name": "Ghost"}, False)]:
            service.verifier.invoke.return_value = {"entity_resolutions": [{**proposal, **override}]}
            output = service._verify_extraction(state)
            self.assertEqual(bool(output["entity_aliases"]), valid)

    def test_third_person_change(self):
        service = DocumentGraphSyncService.__new__(DocumentGraphSyncService)
        service.verifier = Mock()
        text = "Atlas moved its launch to June."
        service.verifier.invoke.return_value = {"missing_relations": [dict(
            source="Atlas", target="June", relation_type="LAUNCH_MONTH", relation_description="Schedule",
            quote=text, temporal_status="future", evidence_chunk_id="c", operation="UPDATE",
            assertion_type="fact", confidence=0.93)]}
        result = service._verify_extraction(dict(extraction=ExtractionResult(entities=[], relations=[]),
            narrator=None, ontology=load_ontology(), prompt_context="fixture", chunks=[dict(chunk_id="c", text=text)]))
        self.assertEqual(result["extraction"].relations[0].operation, "UPDATE")
        self.assertIn("real-world value changed", service.verifier.invoke.call_args.args[0])

    def test_verifier_can_supply_missing_role(self):
        service = DocumentGraphSyncService.__new__(DocumentGraphSyncService)
        service.verifier = Mock()
        text = "my brother is an army officer"
        service.verifier.invoke.return_value = {"missing_relations": [dict(
            source="my brother", target="army officer", relation_type="HAS_OCCUPATION",
            relation_description="Job", evidence_chunk_id="c", quote=text, temporal_status="current")]}
        service.verifier.invoke.return_value["missing_entities"] = [
            dict(canonical_name="army officer", type="Occupation", evidence_chunk_id="c")]
        out = service._verify_extraction(dict(extraction=self.first, narrator="riya", ontology=load_ontology(),
            prompt_context="fixture", chunks=[dict(chunk_id="c", text=text)]))
        self.assertEqual(out["verified_relations_added"], 1)
        self.assertEqual(out["extraction"].entities[-1].type, "Occupation")

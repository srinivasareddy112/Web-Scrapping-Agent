import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.agents import IngestionError, IngestionAgent, QueryPlannerAgent, SourceAnalysisAgent
from app import storage


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.original_path = storage.DB_PATH
        storage.DB_PATH = Path(self.directory.name) / "knowledge.db"

    def tearDown(self):
        storage.DB_PATH = self.original_path
        self.directory.cleanup()

    def test_search_returns_relevant_chunk_and_keeps_id_on_update(self):
        first_id = storage.save_document("https://example.com/a", "Climate report", "Solar energy reduces emissions and helps the climate. " * 40)
        storage.save_document("https://example.com/b", "Cooking", "Pasta and tomatoes are ingredients. " * 40)
        second_id = storage.save_document("https://example.com/a", "Updated climate report", "Solar energy is a renewable climate solution. " * 40)
        results = storage.search_documents("solar climate")
        self.assertEqual(first_id, second_id)
        self.assertEqual(len(storage.get_documents()), 2)
        self.assertEqual(results[0]["source"], "https://example.com/a")
        self.assertIn("renewable", results[0]["text"])

    def test_delete_also_removes_searchable_chunks(self):
        doc_id = storage.save_document("https://example.com/a", "Report", "Machine learning improves retrieval. " * 40)
        self.assertTrue(storage.delete_document(doc_id))
        self.assertEqual(storage.search_documents("machine learning"), [])


class IngestionTests(unittest.TestCase):
    def test_private_and_invalid_urls_are_rejected_before_fetch(self):
        agent = IngestionAgent()
        for url in ("http://127.0.0.1/admin", "http://localhost:8000", "file:///etc/passwd"):
            with self.assertRaises(IngestionError):
                agent.fetch_url(url)

    def test_extraction_removes_script_content(self):
        html = "<html><title> A title </title><body><main><h1>Heading</h1><p>Useful text.</p><script>secret()</script></main></body></html>"
        self.assertEqual(IngestionAgent().extract_title(html), "A title")
        self.assertIn("Useful text.", IngestionAgent().extract_text(html))
        self.assertNotIn("secret", IngestionAgent().extract_text(html))

    @patch("app.agents.query_structured", side_effect=lambda _prompt, fallback, **_kwargs: fallback)
    def test_source_analysis_and_planning_return_useful_metadata(self, _query_structured):
        metadata = SourceAnalysisAgent().analyze(
            "https://example.edu/report", "Renewable energy report", "Renewable energy lowers emissions. Renewable energy investment is growing."
        )
        plan = QueryPlannerAgent().plan("Compare renewable energy investment")
        self.assertIn("renewable", metadata["topics"])
        self.assertGreaterEqual(metadata["quality_score"], 80)
        self.assertIn("renewable", plan["focus_terms"])


if __name__ == "__main__":
    unittest.main()

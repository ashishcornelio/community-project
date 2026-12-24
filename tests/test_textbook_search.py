import unittest

from textbook_search import TextbookSearchEngine, extract_keywords


class TextbookSearchSelectionTests(unittest.TestCase):
    def setUp(self):
        self.engine = TextbookSearchEngine()

    def test_process_question_finds_explanation_outside_chapter_heading(self):
        row = {
            "text": (
                "All green plants can produce food by photosynthesis and are called producers."
            ),
            "chapter_title": "Our Environment",
            "rank": -1.0,
        }
        keywords = extract_keywords("explain the process if photosynthesis")

        self.assertEqual(keywords, ["photosynthesi"])
        results = self.engine._select_results([row], keywords)

        self.assertEqual(len(results), 1)

    def test_short_query_rejects_incidental_mention_without_explanation(self):
        row = {
            "text": "The chapter briefly mentions electricity while discussing metals.",
            "chapter_title": "Metals and Non-metals",
            "rank": -1.0,
        }

        results = self.engine._select_results([row], ["electricity"])

        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()

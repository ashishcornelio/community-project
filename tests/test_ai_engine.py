import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from ai_engine import AIEngine, HybridLLMRouter


class StubRouter:
    def __init__(self, reply):
        self.reply = reply
        self.call = None

    def chat(self, system_prompt, user_prompt, temperature, max_tokens):
        self.call = {
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        return self.reply


class SolveDoubtTests(unittest.TestCase):
    def test_answers_general_questions_without_textbook_search(self):
        router = StubRouter({
            "text": "Here is a complete answer.",
            "provider": "openrouter",
            "model": "test-model",
        })
        engine = AIEngine(router=router)

        result = engine.solve_doubt(
            "Explain how rainbows form",
            subject="Science",
            grade="Class 10",
        )

        self.assertTrue(result["success"])
        self.assertIn("complete answer", result["response"])
        self.assertIn("any topic", router.call["system_prompt"])
        self.assertIn("does not restrict", router.call["user_prompt"])
        self.assertEqual(router.call["max_tokens"], 1800)

    def test_reports_ai_unavailable_instead_of_returning_empty_answer(self):
        router = StubRouter({
            "text": None,
            "provider": "fallback_offline",
            "model": "rule_based",
        })
        result = AIEngine(router=router).solve_doubt("What is photosynthesis?")

        self.assertFalse(result["success"])
        self.assertIn("temporarily unavailable", result["error"])


class LocalFallbackTests(unittest.TestCase):
    def test_skips_downloading_uncached_model_during_request_fallback(self):
        router = HybridLLMRouter(api_key="")
        with tempfile.TemporaryDirectory() as models_dir:
            with patch.dict(os.environ, {
                "LOCAL_MODELS_DIR": models_dir,
                "LOCAL_GGUF_FILE": "not-cached.gguf",
            }):
                self.assertIsNone(router._get_local_engine())

        self.assertTrue(router._local_permanently_unavailable)


class LearningGapTests(unittest.TestCase):
    def test_unattempted_topics_have_no_score_and_attempted_gaps_are_measured(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript("""
            CREATE TABLE subjects (id INTEGER PRIMARY KEY, name TEXT, category TEXT, color TEXT);
            CREATE TABLE topics (id INTEGER PRIMARY KEY, name TEXT, grade_level TEXT, subject_id INTEGER);
            CREATE TABLE quiz_attempts (id INTEGER PRIMARY KEY, topic_id INTEGER, user_id INTEGER, percentage REAL);
            CREATE TABLE learning_gaps (
                topic_id INTEGER, user_id INTEGER, mastery_score REAL, status TEXT, recommended_action TEXT
            );
            INSERT INTO subjects VALUES (1, 'Science', 'School', '#22c55e');
            INSERT INTO topics VALUES (1, 'Forces', 'Class 10', 1);
            INSERT INTO topics VALUES (2, 'Motion', 'Class 10', 1);
            INSERT INTO quiz_attempts VALUES (1, 1, 7, 42);
            INSERT INTO learning_gaps VALUES (2, 7, 100, 'mastered', 'Mastered (100%): ready for advanced practice.');
        """)

        topics = AIEngine(router=StubRouter({})).detect_learning_gaps(7, conn, "10")

        self.assertEqual(topics[0]["status"], "critical_gap")
        self.assertEqual(topics[0]["score"], 42)
        self.assertEqual(topics[1]["status"], "not_started")
        self.assertIsNone(topics[1]["score"])
        self.assertIn("Start with", topics[1]["recommendation"])
        conn.close()


if __name__ == "__main__":
    unittest.main()

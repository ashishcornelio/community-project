"""
LearnSphere AI - Intelligent Learning Engine & Pedagogical Science
Implements a 3-tier hybrid LLM routing architecture:
  Tier 1: OpenRouter free-model pool (via OpenAI SDK with route="fallback")
  Tier 2: Standalone local .gguf failover (LocalGGUFEngine, lazy-loaded)
  Tier 3: Deterministic offline rule-based / verbatim textbook fallback

Covers:
1. Grounded AI Doubt Solver (textbook_search_engine + LLM synthesis)
2. Teach-Back Mode Evaluation (semantic LLM + keyword rubric fallback)
3. Multi-Format & Multilingual Notes Synthesis
4. Mistake Detective & Confidence vs Knowledge Tracker
5. Adaptive Mode Recommendation & Learning Gap Detection
"""

import json
import logging
import os
import re
import threading
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

try:
    from openai import (
        APIConnectionError,
        APIStatusError,
        APITimeoutError,
        AuthenticationError,
        OpenAI,
        RateLimitError,
    )
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False
    OpenAI = None
    APIConnectionError = APIStatusError = APITimeoutError = AuthenticationError = RateLimitError = Exception


DEFAULT_OPENROUTER_FREE_MODELS = [
    "nvidia/nemotron-3.5-super-vl:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "google/gemma-4-26b-a4b-it:free",
    "google/gemma-4-31b-it:free",
    "cohere/north-mini-code:free",
]

LANGUAGE_LABELS = {
    "en": "English",
    "kn": "Kannada (ಕನ್ನಡ)",
    "hi": "Hindi (हिन्दी)",
}


def _extract_json_object(raw_text: str) -> dict | None:
    """Parse a JSON object from LLM output, tolerating ```json code fences."""
    if not raw_text:
        return None
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


class HybridLLMRouter:
    """
    3-tier hybrid LLM router:
      1. OpenRouter free pool (`extra_body={"models": ..., "route": "fallback"}`)
      2. Lazy-initialized local `.gguf` runner (`LocalGGUFEngine`)
      3. Deterministic offline fallback signal (`text=None`)
    """

    def __init__(
        self,
        api_key: str | None = None,
        free_models: list[str] | None = None,
        timeout: float = 30.0,
    ):
        raw_key = (api_key if api_key is not None else os.environ.get("OPENROUTER_API_KEY", "")).strip()
        if raw_key.lower() in ("", "your_openrouter_api_key_here", "none", "null"):
            raw_key = ""
        self.api_key = raw_key
        self.free_models = list(free_models or DEFAULT_OPENROUTER_FREE_MODELS)
        self.timeout = timeout

        self.client = None
        if OPENAI_AVAILABLE and self.api_key:
            self.client = OpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=self.api_key,
                timeout=self.timeout,
                default_headers={
                    "HTTP-Referer": "http://localhost:5000",
                    "X-Title": "LearnSphere AI",
                },
            )

        self._local_engine = None
        self._local_lock = threading.Lock()
        self._local_permanently_unavailable = False

    def _get_local_engine(self):
        """Lazy-initialize LocalGGUFEngine only on first failover event."""
        if self._local_permanently_unavailable:
            return None
        if self._local_engine is not None:
            return self._local_engine

        with self._local_lock:
            if self._local_engine is not None:
                return self._local_engine
            if self._local_permanently_unavailable:
                return None
            try:
                from local_llm import LocalGGUFEngine

                self._local_engine = LocalGGUFEngine()
                return self._local_engine
            except ImportError as exc:
                logger.warning("Local GGUF dependencies missing (%s); skipping Tier 2.", exc)
                self._local_permanently_unavailable = True
                return None
            except Exception as exc:
                logger.warning("Local GGUF initialization failed: %s", exc)
                return None

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.3,
        max_tokens: int = 1024,
    ) -> dict:
        """
        Execute a chat completion across Tier 1 -> Tier 2 -> Tier 3.
        Always returns {"text": str | None, "provider": str, "model": str}.
        """
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        # Tier 1: OpenRouter Free Pool
        if self.client is not None and self.free_models:
            try:
                response = self.client.chat.completions.create(
                    model=self.free_models[0],
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_body={
                        "models": self.free_models,
                        "route": "fallback",
                    },
                )
                content = ""
                if getattr(response, "choices", None):
                    msg = response.choices[0].message
                    content = (getattr(msg, "content", None) or "").strip()
                if content:
                    used_model = getattr(response, "model", None) or self.free_models[0]
                    return {
                        "text": content,
                        "provider": "openrouter",
                        "model": used_model,
                    }
                logger.warning("OpenRouter returned an empty completion; failing over to Tier 2.")
            except (RateLimitError, APIStatusError, APIConnectionError, APITimeoutError, AuthenticationError) as exc:
                logger.warning("OpenRouter tier failed (%s: %s); failing over to local GGUF.", type(exc).__name__, exc)
            except Exception as exc:
                logger.warning("Unexpected OpenRouter error (%s); failing over to local GGUF.", exc)

        # Tier 2: Local .gguf Failover (lazy-loaded on first failover)
        local_engine = self._get_local_engine()
        if local_engine is not None:
            try:
                local_reply = local_engine.chat(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                if local_reply.get("text"):
                    return local_reply
            except Exception as exc:
                logger.warning("Local GGUF inference failed (%s); falling back to Tier 3.", exc)

        # Tier 3: Offline Deterministic Fallback
        return {
            "text": None,
            "provider": "fallback_offline",
            "model": "rule_based",
        }


class AIEngine:
    def __init__(self, router: HybridLLMRouter | None = None):
        self.router = router or HybridLLMRouter()

    def _get_teach_back_rubric(self, topic_slug: str) -> dict:
        rubrics = {
            "photosynthesis": {
                "title": "Photosynthesis in Green Plants",
                "keywords": ["sunlight", "chlorophyll", "water", "carbon dioxide", "glucose", "oxygen"],
                "model_answer": "Green plants capture sunlight using chlorophyll in their leaves. They absorb water from roots and take in carbon dioxide from the air. In the chloroplasts, these raw materials react to create glucose (food energy) and release oxygen into the air.",
                "tip": "Remember to highlight the chemical inputs (water & CO2) and outputs (glucose & oxygen)!",
            },
            "newtons-laws-motion": {
                "title": "Newton's Third Law of Motion",
                "keywords": ["action", "reaction", "equal", "opposite", "force"],
                "model_answer": "Newton's Third Law states that forces always come in pairs. When body A exerts an action force on body B, body B simultaneously exerts an equal and opposite reaction force on body A.",
                "tip": "Make sure to emphasize that action and reaction act on TWO DIFFERENT objects!",
            },
            "linear-equations": {
                "title": "Solving Linear Equations",
                "keywords": ["balance", "variable", "both sides", "inverse", "equal"],
                "model_answer": "A linear equation is like a balance scale where the variable has degree 1. To solve for the unknown, we isolate the variable by performing inverse arithmetic operations equally on both sides.",
                "tip": "Explain the golden rule: whatever you do to the left side must be done to the right side.",
            },
        }
        if topic_slug in rubrics:
            return rubrics[topic_slug]

        # Attempt to enrich rubric from local DB for other Class 8-10 curriculum topics
        try:
            from database import get_db

            conn = get_db()
            row = conn.execute(
                """
                SELECT t.name, t.simple_explanation, t.summary,
                       tb.required_concepts, tb.model_answer, tb.rubric_guide
                FROM topics t
                LEFT JOIN teach_back_prompts tb ON tb.topic_id = t.id
                WHERE t.slug = ?
                """,
                (topic_slug,),
            ).fetchone()
            conn.close()
            if row:
                keywords = ["concept", "example", "reason"]
                if row["required_concepts"]:
                    try:
                        parsed_kw = json.loads(row["required_concepts"])
                        if isinstance(parsed_kw, list) and parsed_kw:
                            keywords = [str(k).lower() for k in parsed_kw]
                    except (TypeError, ValueError):
                        pass
                return {
                    "title": row["name"],
                    "keywords": keywords,
                    "model_answer": row["model_answer"] or row["simple_explanation"] or row["summary"],
                    "tip": row["rubric_guide"] or "Include the core rule and a simple textbook example in your explanation.",
                }
        except Exception:
            pass

        return {
            "title": "Concept Explanation",
            "keywords": ["concept", "example", "reason"],
            "model_answer": "A clear conceptual explanation identifies the main principle, how it works, and an everyday application.",
            "tip": "Add a real-world example to make your explanation even clearer!",
        }

    def evaluate_teach_back(self, topic_slug: str, student_explanation: str) -> dict:
        """
        Teach-Back Mode (Section 12):
        Semantically evaluates student's self-explanation via HybridLLMRouter,
        falling back to the deterministic keyword rubric when offline.
        """
        rubric = self._get_teach_back_rubric(topic_slug)

        system_prompt = (
            "You are a supportive Karnataka State Board (Classes 8-10) teacher evaluating a student's "
            "Teach-Back explanation. Compare the student's explanation semantically against the topic's "
            "key concepts and model answer (accept paraphrases, synonyms, and student-friendly wording).\n"
            "Return ONLY a valid JSON object with exact keys:\n"
            '- "score_pct": integer from 0 to 100\n'
            '- "assessment": short encouraging heading with an emoji\n'
            '- "feedback": 2-3 clear sentences praising what was accurate and naming missing ideas\n'
            '- "found_concepts": list of key concept strings the student covered\n'
            '- "missing_concepts": list of key concept strings the student missed\n'
            '- "pro_tip": one short actionable study tip'
        )
        user_prompt = (
            f"Topic: {rubric['title']}\n"
            f"Expected Key Concepts: {', '.join(rubric['keywords'])}\n"
            f"Model Answer: {rubric['model_answer']}\n\n"
            f"Student's Explanation:\n{student_explanation.strip()}"
        )

        llm_res = self.router.chat(system_prompt, user_prompt, temperature=0.2, max_tokens=500)
        parsed = _extract_json_object(llm_res.get("text") or "")

        if parsed and "score_pct" in parsed and "feedback" in parsed:
            try:
                score_pct = max(0, min(100, int(round(float(parsed["score_pct"])))))
            except (TypeError, ValueError):
                score_pct = 70
            found_concepts = [str(c) for c in (parsed.get("found_concepts") or []) if str(c).strip()]
            missing_concepts = [str(c) for c in (parsed.get("missing_concepts") or []) if str(c).strip()]
            assessment = str(parsed.get("assessment") or "👍 Teach-Back Evaluation").strip()
            feedback = str(parsed.get("feedback") or "").strip()
            pro_tip = str(parsed.get("pro_tip") or rubric["tip"]).strip()

            if feedback:
                return {
                    "success": True,
                    "topic": rubric["title"],
                    "score_pct": score_pct,
                    "assessment": assessment,
                    "feedback": feedback,
                    "found_concepts": found_concepts,
                    "missing_concepts": missing_concepts,
                    "model_answer": rubric["model_answer"],
                    "pro_tip": pro_tip,
                    "points_earned": 25,
                    "provider": llm_res["provider"],
                    "model": llm_res["model"],
                }

        # Tier 3 Deterministic Keyword Rubric Fallback
        explanation_lower = student_explanation.lower()
        found_keywords = [kw for kw in rubric["keywords"] if kw in explanation_lower]
        missing_keywords = [kw for kw in rubric["keywords"] if kw not in explanation_lower]

        score_pct = int((len(found_keywords) / len(rubric["keywords"])) * 100) if rubric["keywords"] else 70

        if score_pct >= 80:
            assessment = "🌟 Outstanding Explanation!"
            feedback = (
                f"You captured almost all the essential concepts ({', '.join(found_keywords)}). "
                "Your explanation shows deep conceptual understanding."
            )
        elif score_pct >= 50:
            assessment = "👍 Good Attempt - Needs A Few Key Details"
            feedback = (
                f"You correctly mentioned {', '.join(found_keywords)}. "
                f"To make it complete, be sure to also explain how **{', '.join(missing_keywords[:2])}** fit into the process."
            )
        else:
            assessment = "🌱 Foundation Building - Keep Going!"
            starter = (
                f"You started well by mentioning {', '.join(found_keywords)}, "
                if found_keywords
                else "You started well, "
            )
            feedback = (
                f"{starter}but missed some critical elements such as **{', '.join(missing_keywords[:3])}**. "
                "Read the model answer below and try explaining it once more!"
            )

        return {
            "success": True,
            "topic": rubric["title"],
            "score_pct": score_pct,
            "assessment": assessment,
            "feedback": feedback,
            "found_concepts": found_keywords,
            "missing_concepts": missing_keywords,
            "model_answer": rubric["model_answer"],
            "pro_tip": rubric["tip"],
            "points_earned": 25,
            "provider": "fallback_offline",
            "model": "rule_based",
        }

    def classify_confidence(self, is_correct: bool, confidence_level: str) -> dict:
        """
        Confidence vs Knowledge Tracker (Section 9):
        Combines correctness and confidence to classify student learning state without permanent labels.
        """
        if is_correct:
            if confidence_level == "very_sure":
                return {
                    "classification": "mastery_confirmed",
                    "badge": "🏆 Mastery Confirmed",
                    "message": "High accuracy with strong confidence! You have demonstrated solid command over this concept.",
                    "recommendation": "Ready for Challenge Mode advanced problems and cross-topic applications.",
                }
            return {
                "classification": "retrieval_needed",
                "badge": "🤔 Correct, But Low Confidence",
                "message": "You got this right, but felt unsure. This suggests you have partial understanding that needs reinforcement.",
                "recommendation": "Complete 2 retrieval practice questions or flashcards to build conviction.",
            }

        if confidence_level == "very_sure":
            return {
                "classification": "misconception_warning",
                "badge": "⚠️ High-Confidence Misconception",
                "message": "You felt very confident, but the answer was incorrect! This indicates a specific conceptual misconception rather than a careless slip.",
                "recommendation": "Review the Mistake Detective explanation below to unlearn the misunderstanding.",
            }
        return {
            "classification": "foundation_needed",
            "badge": "💡 Foundational Support Recommended",
            "message": "You were unsure and encountered difficulty. Don't worry—learning takes iteration!",
            "recommendation": "Switch to Foundation Mode to review prerequisite analogies and guided steps.",
        }

    def recommend_learning_path(self, quiz_score_pct: float, gap_count: int, confidence_history: list) -> str:
        """
        Adaptive Learning Path Recommendation (Section 6):
        Recommends Foundation, Standard, or Challenge mode based on verifiable progress.
        """
        if quiz_score_pct >= 85 and gap_count == 0:
            return "Challenge"
        if quiz_score_pct < 60 or gap_count >= 2:
            return "Foundation"
        return "Standard"

    def solve_doubt(
        self,
        query: str,
        subject: str = "General",
        language: str = "en",
        grade: str = None,
        textbook_id: int = None,
    ) -> dict:
        """
        AI Doubt Solver (Section 20), grounded in the local textbook PDF library.

        1. Always runs `textbook_search_engine.search(...)` first.
        2. If `result["found"]` is False, returns immediately WITHOUT calling any LLM
           (strict zero-hallucination guardrail).
        3. If `result["found"]` is True, passes retrieved textbook passages to
           `HybridLLMRouter` to produce a clear, grounded explanation while preserving
           every textbook citation, page number, and `read_url`.
        """
        from textbook_search import textbook_search_engine

        class_num = None
        if grade:
            match = re.search(r"(8|9|10)", str(grade))
            if match:
                class_num = int(match.group(1))

        result = textbook_search_engine.search(
            query,
            class_num=class_num,
            subject=subject,
            book_id=textbook_id,
        )
        result["language"] = language

        # Strict zero-hallucination guardrail: never call an LLM when no passage matches
        if not result.get("found"):
            result["llm_provider"] = "none"
            result["llm_model"] = "textbook_search_only"
            return result

        citations = result.get("results") or []
        passages_block = []
        source_lines = []
        for idx, c in enumerate(citations, start=1):
            chapter_label = (
                f"Chapter {c['chapter_no']}: {c['chapter_title']}"
                if c.get("chapter_no") and c.get("chapter_title")
                else (c.get("chapter_title") or "Chapter not detected")
            )
            page_label = c.get("page_label") or str(c.get("page_no", ""))
            page_line = f"Page {page_label}"
            if c.get("printed_page") and str(c["printed_page"]) != str(c.get("page_no")):
                page_line += f" (PDF page {c['page_no']})"

            passages_block.append(
                f"[Source {idx}]\n"
                f"Book: {c.get('book_title')}\n"
                f"Class: {c.get('class_num')} | Subject: {c.get('subject')}\n"
                f"Chapter: {chapter_label}\n"
                f"Page: {page_line}\n"
                f"Read URL: {c.get('read_url')}\n"
                f"Textbook Excerpt:\n{c.get('excerpt', '')}"
            )
            source_lines.append(
                f"**{c.get('book_title')}**\n"
                f"*{chapter_label}* | **{page_line}**\n"
                f"> {c.get('excerpt', '')}\n\n"
                f"[Open this textbook page]({c.get('read_url')})"
            )

        lang_name = LANGUAGE_LABELS.get(language, "English")
        system_prompt = (
            "You are a Karnataka State Board (Classes 8, 9, and 10) study tutor inside LearnSphere AI.\n"
            "STRICT GROUNDING RULE:\n"
            "- Answer the student's doubt clearly and simply using ONLY the facts, definitions, formulas, "
            "and examples present in the provided textbook passage(s).\n"
            "- Do NOT add outside facts, unverified formulas, or information not supported by the passage(s).\n"
            "- If the passage only partially answers the question, state clearly what the textbook passage explains.\n"
            f"- Write your explanation in {lang_name}.\n"
            "- Cite the exact book title, chapter, and page number in your explanation."
        )
        user_prompt = (
            f"Student's Question: {query}\n\n"
            "Retrieved Karnataka State Board Textbook Passages:\n\n"
            + "\n\n---\n\n".join(passages_block)
        )

        llm_res = self.router.chat(system_prompt, user_prompt, temperature=0.2, max_tokens=700)
        if llm_res.get("text"):
            result["verbatim_response"] = result.get("response", "")
            result["response"] = (
                "### Textbook-Grounded Explanation\n\n"
                + llm_res["text"].strip()
                + "\n\n---\n\n"
                + "### Textbook Reference & Page Link\n\n"
                + "\n\n---\n\n".join(source_lines)
            )
            result["llm_provider"] = llm_res["provider"]
            result["llm_model"] = llm_res["model"]
        else:
            result["llm_provider"] = "fallback_offline"
            result["llm_model"] = "textbook_search_verbatim"

        return result

    def _build_template_notes(self, topic: dict, format_type: str, language: str) -> str:
        localized_explanations = {
            "kn": topic.get("kannada_explanation"),
            "hi": topic.get("hindi_explanation"),
        }
        summary = localized_explanations.get(language) or topic.get("summary") or ""
        key_points = topic.get("pointwise_notes") or topic.get("simple_explanation") or ""
        exam_notes = topic.get("exam_ready_notes") or ""
        formula = topic.get("formula_box") or ""
        example = topic.get("real_life_example") or ""

        if format_type == "short_notes":
            sections = [f"### Key idea\n{summary}", f"### Key points\n{key_points}"]
            if formula:
                sections.append(f"### Formula / key terms\n{formula}")
            if example:
                sections.append(f"### Example\n{example}")
            if exam_notes:
                sections.append(f"### Exam focus\n{exam_notes}")
            return "\n\n".join(sections)

        sections = [f"### Important points\n{key_points}"]
        if formula:
            sections.append(f"### Formula / key terms\n{formula}")
        if exam_notes:
            sections.append(f"### Exam focus\n{exam_notes}")
        return "\n\n".join(sections)

    def generate_notes(self, topic: dict, format_type: str = "short_notes", language: str = "en") -> dict:
        """Build notes from the selected topic's curated curriculum content."""
        if format_type == "mind_map":
            localized_explanations = {
                "kn": topic.get("kannada_explanation"),
                "hi": topic.get("hindi_explanation"),
            }
            summary = localized_explanations.get(language) or topic.get("summary") or ""
            key_points = topic.get("pointwise_notes") or topic.get("simple_explanation") or ""
            exam_notes = topic.get("exam_ready_notes") or ""
            formula = topic.get("formula_box") or ""

            branches = [
                {"name": "Core idea", "children": [{"name": summary[:48]}] if summary else []},
                {
                    "name": "Key points",
                    "children": [
                        {"name": re.sub(r"^[\s•*\-\d.]+", "", line)[:34]}
                        for line in key_points.splitlines()
                        if line.strip()
                    ][:3],
                },
            ]
            if formula:
                branches.append({"name": "Formula / terms", "children": [{"name": formula.splitlines()[0][:34]}]})
            if exam_notes:
                branches.append({"name": "Exam focus", "children": [{"name": exam_notes.splitlines()[0][:34]}]})
            return {
                "success": True,
                "format": format_type,
                "title": topic["name"],
                "subject": topic.get("subject_name", ""),
                "grade_level": topic.get("grade_level", ""),
                "mind_map_data": {"name": topic["name"], "children": branches},
                "provider": "rule_based",
                "model": "mind_map_builder",
            }

        lang_name = LANGUAGE_LABELS.get(language, "English")
        format_instruction = (
            "Create crisp, student-friendly Short Revision Notes with sections: "
            "`### Key Idea`, `### Key Points`, `### Formulas & Rules` (if applicable), "
            "`### Real-Life Example`, and `### Exam Focus`."
            if format_type == "short_notes"
            else "Create concise bulleted Important Points & Formulas for quick board exam revision, "
            "using `### Important Points`, `### Key Formulas & Terms`, and `### Exam Tips`."
        )
        system_prompt = (
            "You are a Karnataka State Board (Classes 8-10) study notes writer.\n"
            f"{format_instruction}\n"
            f"Write in {lang_name}. Stay strictly faithful to the provided curriculum material "
            "without adding unrelated syllabus content. Use clean Markdown (`### ` headings, bullet lists, **bold**)."
        )
        user_prompt = (
            f"Topic: {topic.get('name', '')}\n"
            f"Subject: {topic.get('subject_name', '')}\n"
            f"Grade Level: {topic.get('grade_level', '')}\n"
            f"Textbook Ref: {topic.get('textbook_ref', '')}\n\n"
            f"Summary:\n{topic.get('summary', '')}\n\n"
            f"Simple Explanation:\n{topic.get('simple_explanation', '')}\n\n"
            f"Pointwise Notes:\n{topic.get('pointwise_notes', '')}\n\n"
            f"Detailed Explanation:\n{topic.get('detailed_explanation', '')}\n\n"
            f"Formula Box:\n{topic.get('formula_box', '')}\n\n"
            f"Real-Life Example:\n{topic.get('real_life_example', '')}\n\n"
            f"Exam Ready Notes:\n{topic.get('exam_ready_notes', '')}\n\n"
            f"Kannada Explanation:\n{topic.get('kannada_explanation', '')}\n\n"
            f"Hindi Explanation:\n{topic.get('hindi_explanation', '')}"
        )

        llm_res = self.router.chat(system_prompt, user_prompt, temperature=0.25, max_tokens=800)
        if llm_res.get("text"):
            return {
                "success": True,
                "format": format_type,
                "title": topic["name"],
                "subject": topic.get("subject_name", ""),
                "grade_level": topic.get("grade_level", ""),
                "content": llm_res["text"].strip(),
                "provider": llm_res["provider"],
                "model": llm_res["model"],
            }

        content = self._build_template_notes(topic, format_type, language)
        return {
            "success": True,
            "format": format_type,
            "title": topic["name"],
            "subject": topic.get("subject_name", ""),
            "grade_level": topic.get("grade_level", ""),
            "content": content,
            "provider": "fallback_offline",
            "model": "rule_based",
        }

    def detect_learning_gaps(self, user_id: int, conn, grade_num: str) -> list:
        """Return mastery and revision status for school topics in the selected class."""
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT t.id AS topic_id, t.name AS topic_name, t.grade_level,
                   s.name AS subject_name, s.color AS subject_color,
                   COUNT(qa.id) AS attempts,
                   AVG(qa.percentage) AS average_score,
                   lg.mastery_score, lg.status, lg.recommended_action
            FROM topics t
            JOIN subjects s ON s.id = t.subject_id AND s.category = 'School'
            LEFT JOIN quiz_attempts qa ON qa.topic_id = t.id AND qa.user_id = ?
            LEFT JOIN learning_gaps lg ON lg.topic_id = t.id AND lg.user_id = ?
            WHERE t.grade_level LIKE ?
            GROUP BY t.id, s.id, lg.mastery_score, lg.status, lg.recommended_action
            ORDER BY s.id, t.id
            """,
            (user_id, user_id, f"%{grade_num}%"),
        )

        topics = []
        for row in cursor.fetchall():
            attempts = row["attempts"]
            score = row["mastery_score"]
            if score is None:
                score = row["average_score"] or 0
            score = round(float(score), 1)

            status = row["status"]
            if status not in ("critical_gap", "needs_revision", "in_progress", "mastered"):
                if attempts == 0:
                    status = "not_started"
                elif score < 50:
                    status = "critical_gap"
                elif score < 70:
                    status = "needs_revision"
                else:
                    status = "mastered"

            recommendation = row["recommended_action"]
            if not recommendation:
                recommendation = {
                    "not_started": "Start with the simple explanation, then try a short practice quiz.",
                    "critical_gap": "Review the foundation notes and work through a guided example.",
                    "needs_revision": "Review recent mistakes and practise this topic again.",
                    "in_progress": "Continue practising this topic to strengthen recall.",
                    "mastered": "Topic mastered. Move on to another syllabus topic.",
                }[status]

            topics.append(
                {
                    "topic_id": row["topic_id"],
                    "topic_name": row["topic_name"],
                    "grade_level": row["grade_level"],
                    "subject_name": row["subject_name"],
                    "subject_color": row["subject_color"],
                    "attempts": attempts,
                    "score": score,
                    "status": status,
                    "recommendation": recommendation,
                }
            )
        return topics


ai_engine = AIEngine()

import pytest
from starlette.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    return TestClient(app)




















def test_crawler_pipeline_open_apis():
    import json

    from app.pipeline.domain.models import ParsedPage
    from app.pipeline.parsers.base import all_parsers

    # 1. Verify opentrivia_quiz parser is registered
    parsers = all_parsers()
    assert "opentrivia_quiz" in parsers

    # 2. Test opentrivia parser logic with sample JSON payload
    sample_json = json.dumps(
        {
            "response_code": 0,
            "results": [
                {
                    "type": "multiple",
                    "difficulty": "medium",
                    "category": "Science: Mathematics",
                    "question": "What is the square root of 64?",
                    "correct_answer": "8",
                    "incorrect_answers": ["6", "7", "9"],
                },
                {
                    "type": "boolean",
                    "difficulty": "easy",
                    "category": "Science: Computers",
                    "question": "HTML stands for HyperText Markup Language.",
                    "correct_answer": "True",
                    "incorrect_answers": ["False"],
                },
            ],
        }
    )
    parser_fn = parsers["opentrivia_quiz"]
    page: ParsedPage = parser_fn(sample_json, "https://opentdb.com/api.php?amount=2")
    assert len(page.questions) == 2

    # Verify first question
    q1 = page.questions[0]
    assert q1.content == "What is the square root of 64?"
    assert q1.question_type == "MULTIPLE_CHOICE"
    assert q1.difficulty == "UNDERSTANDING"
    assert len(q1.choices) == 4
    correct_choices = [c for c in q1.choices if c["is_correct"]]
    assert len(correct_choices) == 1
    assert correct_choices[0]["content"] == "8"

    # Verify second question
    q2 = page.questions[1]
    assert q2.content == "HTML stands for HyperText Markup Language."
    assert q2.difficulty == "RECOGNITION"
    assert len(q2.choices) == 2
    correct_tf = [c for c in q2.choices if c["is_correct"]]
    assert len(correct_tf) == 1
    assert correct_tf[0]["content"] == "True"

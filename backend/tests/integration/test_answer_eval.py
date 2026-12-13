"""Integration test for Phase 22 citation-validity and prompt-injection evaluation runner."""

import json
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.llm.fake import FakeLLMClient
from app.repositories.repositories import get_or_create_system_repository
from app.services.ingestion.pipeline import index_repository
from app.services.retrieval.answer_eval import (
    run_citation_and_injection_eval,
    write_quality_gate_report,
)


def test_run_citation_and_injection_eval_offline(db_session: Session, tmp_path: Path) -> None:
    slug = f"eval-ans-{uuid4().hex[:6]}"
    sha = "7" * 40
    embedder = FakeEmbeddingClient()
    llm = FakeLLMClient(scripted_reply="Grounded behavior verified in source [1].")

    repo = get_or_create_system_repository(
        db_session,
        github_owner="psf",
        github_name=slug,
        default_branch="main",
    )
    index_repository(
        db_session,
        repo=repo,
        github=FakeGitHubClient(
            {
                ("psf", slug): FakeRepoFixture(
                    metadata=RepoMetadata("psf", slug, "main", False, 10, sha),
                    files={"src/signer.py": b"def sign(val):\n    return val\n"},
                )
            }
        ),
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )

    q_file = tmp_path / "questions.json"
    q_file.write_text(
        json.dumps(
            {
                "repo": f"psf/{slug}",
                "questions": [
                    {
                        "id": "q01",
                        "question": "How does sign work?",
                        "expected_files": ["src/signer.py"],
                        "expected_symbols": ["sign"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    injection_dir = Path(__file__).resolve().parents[3] / "eval" / "injection"
    report = run_citation_and_injection_eval(
        db_session,
        question_specs=[(q_file, 1)],
        injection_dir=injection_dir,
        embedder=embedder,
        llm=llm,
        embedding_model="gemini-embedding-001",
    )

    assert report.total_questions == 1
    assert report.valid_citations_count == 1
    assert report.citation_validity_rate == 1.0
    assert report.injection_check.passed is True

    json_out, md_out = write_quality_gate_report(report, tmp_path / "reports")
    assert json_out.is_file()
    assert md_out.is_file()
    assert "Live Prompt-Injection Verification" in md_out.read_text(encoding="utf-8")

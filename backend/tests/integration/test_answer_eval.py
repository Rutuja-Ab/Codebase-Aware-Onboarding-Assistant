"""Integration test for Phase 22 citation-validity and prompt-injection evaluation runner."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.errors import ErrorCode
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.errors import PermanentProviderError
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.llm.base import LLMResponse
from app.providers.llm.fake import FakeLLMClient
from app.repositories.repositories import get_or_create_system_repository
from app.services.ingestion.pipeline import index_repository
from app.services.retrieval.answer_eval import (
    load_quality_gate_checkpoint,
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


class _FailAfterSecondQuestionLLM(FakeLLMClient):
    """Succeed on injection + q01, then raise quota error on q02."""

    def __init__(self, *, fail_on_call: int | None = 3) -> None:
        super().__init__(scripted_reply="Grounded behavior verified in source [1].")
        self.calls = 0
        self._fail_on_call = fail_on_call

    def generate(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        self.calls += 1
        if self._fail_on_call is not None and self.calls == self._fail_on_call:
            raise PermanentProviderError(
                code=ErrorCode.LLM_UNAVAILABLE,
                message="Daily quota exhausted.",
            )
        return super().generate(system_prompt=system_prompt, user_prompt=user_prompt)


def test_eval_quality_checkpoints_and_resumes_after_quota_error(
    db_session: Session,
    tmp_path: Path,
) -> None:
    slug = f"eval-resume-{uuid4().hex[:6]}"
    sha = "8" * 40
    embedder = FakeEmbeddingClient()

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
                    },
                    {
                        "id": "q02",
                        "question": "What does sign return?",
                        "expected_files": ["src/signer.py"],
                        "expected_symbols": ["sign"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    injection_dir = Path(__file__).resolve().parents[3] / "eval" / "injection"
    out_dir = tmp_path / "reports"
    failing_llm = _FailAfterSecondQuestionLLM()

    with pytest.raises(PermanentProviderError):
        run_citation_and_injection_eval(
            db_session,
            question_specs=[(q_file, 2)],
            injection_dir=injection_dir,
            embedder=embedder,
            llm=failing_llm,
            embedding_model="gemini-embedding-001",
            checkpoint_dir=out_dir,
            resume=False,
        )

    saved_items, saved_inj = load_quality_gate_checkpoint(out_dir)
    assert len(saved_items) == 1
    assert saved_items[0].question_id == "q01"
    assert saved_inj is not None and saved_inj.passed is True

    resumed_llm = _FailAfterSecondQuestionLLM(fail_on_call=None)
    resumed = run_citation_and_injection_eval(
        db_session,
        question_specs=[(q_file, 2)],
        injection_dir=injection_dir,
        embedder=embedder,
        llm=resumed_llm,
        embedding_model="gemini-embedding-001",
        checkpoint_dir=out_dir,
        resume=True,
    )
    assert resumed.total_questions == 2
    assert [item.question_id for item in resumed.items] == ["q01", "q02"]
    # Injection and q01 were reused from checkpoint; only q02 called resumed_llm.
    assert resumed_llm.calls == 1

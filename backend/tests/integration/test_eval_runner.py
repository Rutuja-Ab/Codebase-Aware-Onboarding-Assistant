"""Integration tests for Phase 8 AST-vs-naive evaluation runner and report writer."""

import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.services.retrieval.eval_metrics import EvalQuestion, ExpectedLineSpan
from app.services.retrieval.eval_runner import (
    load_eval_questions,
    run_ast_vs_naive_eval,
    write_eval_report,
)


def test_load_eval_questions_reads_psf_requests_set() -> None:
    questions_path = (
        Path(__file__).resolve().parents[3] / "eval" / "questions" / "psf_requests.json"
    )
    repo_name, questions = load_eval_questions(questions_path)

    assert repo_name == "psf/requests"
    assert len(questions) == 15
    assert questions[0].id == "q01"
    assert "src/requests/sessions.py" in questions[0].expected_files


def test_load_eval_questions_reads_pallets_itsdangerous_set() -> None:
    questions_path = (
        Path(__file__).resolve().parents[3] / "eval" / "questions" / "pallets_itsdangerous.json"
    )
    repo_name, questions = load_eval_questions(questions_path)

    assert repo_name == "pallets/itsdangerous"
    assert len(questions) == 15
    assert questions[0].id == "q01"
    assert "src/itsdangerous/signer.py" in questions[0].expected_files


def test_load_eval_questions_reads_tessil_ordered_map_cpp_set() -> None:
    questions_path = (
        Path(__file__).resolve().parents[3] / "eval" / "questions" / "tessil_ordered_map.json"
    )
    repo_name, questions = load_eval_questions(questions_path)

    assert repo_name == "Tessil/ordered-map"
    assert len(questions) == 15
    assert questions[0].id == "q01"
    assert "include/tsl/ordered_hash.h" in questions[0].expected_files


def test_eval_runner_compares_ast_vs_naive_and_writes_reports(
    db_session: Session,
    tmp_path: Path,
) -> None:
    sha = "9" * 40
    github = FakeGitHubClient(
        {
            ("psf", "evaldemo"): FakeRepoFixture(
                metadata=RepoMetadata("psf", "evaldemo", "main", False, 20, sha),
                files={
                    "src/sessions.py": (
                        b"class Session:\n"
                        b"    def prepare_request(self, req):\n"
                        b"        return req\n\n"
                        b"    def send_request(self, prep):\n"
                        b"        return prep\n"
                    ),
                    "src/auth.py": (
                        b"class HTTPBasicAuth:\n"
                        b"    def apply_header(self, r):\n"
                        b"        return r\n"
                    ),
                },
            )
        }
    )
    embedder = FakeEmbeddingClient()
    questions = [
        EvalQuestion(
            id="q1",
            question="How does Session.prepare_request work?",
            expected_files=("src/sessions.py",),
            expected_symbols=("Session.prepare_request",),
            expected_spans=(ExpectedLineSpan("src/sessions.py", 2, 3),),
        ),
        EvalQuestion(
            id="q2",
            question="How does HTTPBasicAuth.apply_header work?",
            expected_files=("src/auth.py",),
            expected_symbols=("HTTPBasicAuth.apply_header",),
            expected_spans=(ExpectedLineSpan("src/auth.py", 2, 3),),
        ),
    ]

    report = run_ast_vs_naive_eval(
        db_session,
        owner="psf",
        name="evaldemo",
        default_branch="main",
        questions=questions,
        github=github,
        embedder=embedder,
        embedding_model="gemini-embedding-001",
        chunk_max_tokens=20,
        sweep_budgets=(20, 6000),
    )

    assert report.indexed_sha == sha
    assert report.config.embedding_dim == 768
    assert report.ast_summary.total_questions == 2
    assert report.naive_summary.total_questions == 2
    assert report.ast_summary.file_hit_rate == 1.0
    assert report.ast_summary.symbol_hit_rate == 1.0
    assert len(report.budget_sweep) == 2

    json_path, md_path = write_eval_report(report, tmp_path / "reports")
    assert json_path.is_file()
    assert md_path.is_file()
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed["indexed_sha"] == sha
    assert len(parsed["budget_sweep"]) == 2
    assert "## Context Budget Sweep" in md_path.read_text(encoding="utf-8")
    assert "AST vs. Naive Baseline" in md_path.read_text(encoding="utf-8")

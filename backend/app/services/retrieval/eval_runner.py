"""Controlled AST-vs-naive evaluation runner and reproducible report writer (FR-10.1-10.5)."""

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.enums import ChunkingStrategy, JobStatus
from app.providers.embeddings.base import EmbeddingClient
from app.providers.github.base import GitHubClient
from app.repositories.repositories import get_or_create_system_repository
from app.services.ingestion.pipeline import index_repository
from app.services.retrieval.eval_metrics import (
    EvalQuestion,
    QuestionEvalResult,
    StrategyEvalSummary,
    evaluate_question_hits,
    summarize_eval,
)
from app.services.retrieval.fusion import DEFAULT_RRF_K
from app.services.retrieval.service import retrieve_context

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class EvalConfigSnapshot:
    """Recorded parameters ensuring every evaluation report is reproducible (FR-10.5)."""

    embedding_model: str
    embedding_dim: int
    chunk_max_tokens: int
    top_k_vector: int
    top_k_keyword: int
    top_k_symbol: int
    context_token_budget: int
    rrf_k: int


@dataclass(frozen=True, slots=True)
class EvalComparisonReport:
    """Side-by-side AST vs naive evaluation report for one repository and commit."""

    repo_full_name: str
    indexed_sha: str
    generated_at: str
    config: EvalConfigSnapshot
    ast_summary: StrategyEvalSummary
    naive_summary: StrategyEvalSummary


def load_eval_questions(path: Path) -> tuple[str, list[EvalQuestion]]:
    """Load and validate an evaluation question JSON file from eval/questions/."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "repo" not in raw or "questions" not in raw:
        raise ValueError(f"Invalid eval question file format: {path}")

    repo_name = str(raw["repo"]).strip()
    questions: list[EvalQuestion] = []
    for entry in raw["questions"]:
        questions.append(
            EvalQuestion(
                id=str(entry["id"]),
                question=str(entry["question"]),
                expected_files=tuple(str(x) for x in entry.get("expected_files", [])),
                expected_symbols=tuple(str(x) for x in entry.get("expected_symbols", [])),
            )
        )
    if not questions:
        raise ValueError(f"Eval question file has no questions: {path}")
    return repo_name, questions


def _evaluate_strategy(
    session: Session,
    *,
    strategy: ChunkingStrategy,
    owner: str,
    name: str,
    default_branch: str,
    questions: list[EvalQuestion],
    github: GitHubClient,
    embedder: EmbeddingClient,
    config: EvalConfigSnapshot,
    max_source_files: int,
    max_source_mb: int,
    embed_batch_size: int,
    cpp_extensions: Sequence[str] | None = None,
) -> tuple[str, StrategyEvalSummary]:
    logger.info(
        "Starting evaluation indexing: repo=%s/%s strategy=%s",
        owner,
        name,
        strategy.value,
    )
    repo = get_or_create_system_repository(
        session,
        github_owner=owner,
        github_name=name,
        default_branch=default_branch,
        is_sample=False,
        chunking_strategy=strategy,
    )
    index_res = index_repository(
        session,
        repo=repo,
        github=github,
        embedder=embedder,
        embedding_model=config.embedding_model,
        chunk_max_tokens=config.chunk_max_tokens,
        cpp_extensions=cpp_extensions,
        max_source_files=max_source_files,
        max_source_mb=max_source_mb,
        embed_batch_size=embed_batch_size,
    )
    if index_res.status != JobStatus.SUCCEEDED.value or not index_res.indexed_sha:
        raise RuntimeError(
            f"Indexing failed for {owner}/{name} ({strategy.value}): "
            f"{index_res.error_code} {index_res.error_detail}"
        )
    logger.info(
        "Running %d evaluation queries: repo=%s/%s strategy=%s chunks=%d",
        len(questions),
        owner,
        name,
        strategy.value,
        index_res.chunks_total,
    )

    results: list[QuestionEvalResult] = []
    for question in questions:
        ctx = retrieve_context(
            session,
            repo_id=repo.id,
            query=question.question,
            embedder=embedder,
            top_k_vector=config.top_k_vector,
            top_k_keyword=config.top_k_keyword,
            top_k_symbol=config.top_k_symbol,
            context_token_budget=config.context_token_budget,
            rrf_k=config.rrf_k,
        )
        results.append(evaluate_question_hits(question, ctx.items))

    return index_res.indexed_sha, summarize_eval(strategy.value, results)


def run_ast_vs_naive_eval(
    session: Session,
    *,
    owner: str,
    name: str,
    default_branch: str,
    questions: list[EvalQuestion],
    github: GitHubClient,
    embedder: EmbeddingClient,
    embedding_model: str,
    chunk_max_tokens: int = 512,
    cpp_extensions: Sequence[str] | None = None,
    max_source_files: int = 2000,
    max_source_mb: int = 50,
    embed_batch_size: int = 32,
    top_k_vector: int = 20,
    top_k_keyword: int = 20,
    top_k_symbol: int = 20,
    context_token_budget: int = 6000,
    rrf_k: int = DEFAULT_RRF_K,
    on_strategy_complete: Callable[[], None] | None = None,
) -> EvalComparisonReport:
    """Index owner/name under both AST and naive strategies and compare hit-rates."""
    config = EvalConfigSnapshot(
        embedding_model=embedding_model,
        embedding_dim=embedder.dimension,
        chunk_max_tokens=chunk_max_tokens,
        top_k_vector=top_k_vector,
        top_k_keyword=top_k_keyword,
        top_k_symbol=top_k_symbol,
        context_token_budget=context_token_budget,
        rrf_k=rrf_k,
    )

    ast_sha, ast_summary = _evaluate_strategy(
        session,
        strategy=ChunkingStrategy.AST,
        owner=owner,
        name=name,
        default_branch=default_branch,
        questions=questions,
        github=github,
        embedder=embedder,
        config=config,
        max_source_files=max_source_files,
        max_source_mb=max_source_mb,
        embed_batch_size=embed_batch_size,
        cpp_extensions=cpp_extensions,
    )
    if on_strategy_complete is not None:
        on_strategy_complete()
    naive_sha, naive_summary = _evaluate_strategy(
        session,
        strategy=ChunkingStrategy.NAIVE,
        owner=owner,
        name=name,
        default_branch=default_branch,
        questions=questions,
        github=github,
        embedder=embedder,
        config=config,
        max_source_files=max_source_files,
        max_source_mb=max_source_mb,
        embed_batch_size=embed_batch_size,
        cpp_extensions=cpp_extensions,
    )
    if on_strategy_complete is not None:
        on_strategy_complete()
    if ast_sha != naive_sha:
        raise RuntimeError(
            f"Controlled comparison violated: AST SHA {ast_sha} != naive SHA {naive_sha}"
        )

    return EvalComparisonReport(
        repo_full_name=f"{owner}/{name}",
        indexed_sha=ast_sha,
        generated_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        config=config,
        ast_summary=ast_summary,
        naive_summary=naive_summary,
    )


def _format_markdown_report(report: EvalComparisonReport) -> str:
    ast = report.ast_summary
    naive = report.naive_summary
    cfg = report.config
    lines = [
        f"# Evaluation Report: {report.repo_full_name}",
        "",
        f"- **Generated at:** `{report.generated_at}`",
        f"- **Commit SHA:** `{report.indexed_sha}`",
        f"- **Embedding model:** `{cfg.embedding_model}` (`dim={cfg.embedding_dim}`)",
        f"- **Chunk max tokens:** `{cfg.chunk_max_tokens}`",
        (
            f"- **Retrieval:** `top_k_vector={cfg.top_k_vector}`, "
            f"`top_k_keyword={cfg.top_k_keyword}`, `top_k_symbol={cfg.top_k_symbol}`, "
            f"`budget={cfg.context_token_budget}`, `rrf_k={cfg.rrf_k}`"
        ),
        "",
        "## AST vs. Naive Baseline",
        "",
        "| Metric | AST-aware | Naive baseline | Delta |",
        "|---|---|---|---|",
        (
            f"| File hit-rate | {ast.file_hit_rate:.1%} | {naive.file_hit_rate:.1%} | "
            f"{(ast.file_hit_rate - naive.file_hit_rate):+.1%} |"
        ),
        (
            f"| Symbol hit-rate | {ast.symbol_hit_rate:.1%} | {naive.symbol_hit_rate:.1%} | "
            f"{(ast.symbol_hit_rate - naive.symbol_hit_rate):+.1%} |"
        ),
        (
            f"| Any hit-rate | {ast.any_hit_rate:.1%} | {naive.any_hit_rate:.1%} | "
            f"{(ast.any_hit_rate - naive.any_hit_rate):+.1%} |"
        ),
        "",
        "## Per-Question Breakdown",
        "",
        "| ID | AST file | AST symbol | Naive file | Naive symbol |",
        "|---|---|---|---|---|",
    ]
    for ast_r, naive_r in zip(ast.results, naive.results, strict=True):
        lines.append(
            f"| {ast_r.question_id} | "
            f"{'PASS' if ast_r.file_hit else 'MISS'} | "
            f"{'PASS' if ast_r.symbol_hit else 'MISS'} | "
            f"{'PASS' if naive_r.file_hit else 'MISS'} | "
            f"{'PASS' if naive_r.symbol_hit else 'MISS'} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_eval_report(report: EvalComparisonReport, out_dir: Path) -> tuple[Path, Path]:
    """Write JSON and Markdown comparison reports to out_dir and return their paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = report.repo_full_name.replace("/", "_")
    json_path = out_dir / f"{slug}_ast_vs_naive.json"
    md_path = out_dir / f"{slug}_ast_vs_naive.md"

    json_path.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    md_path.write_text(_format_markdown_report(report), encoding="utf-8")
    return json_path, md_path

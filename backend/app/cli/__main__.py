"""Management CLI commands (ARCHITECTURE §3.2)."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from app.core.config import Settings, load_settings
from app.core.logging import configure_logging
from app.db.readiness import verify_startup_embedding_dimension
from app.db.session import create_db_engine, create_session_factory
from app.models.enums import ChunkingStrategy
from app.providers.embeddings.gemini import GeminiEmbeddingClient
from app.providers.github.http import HttpGitHubClient
from app.providers.llm.base import LLMClient
from app.providers.llm.fake import FakeLLMClient
from app.providers.llm.gemini import GeminiLLMClient
from app.repositories.repositories import get_or_create_system_repository
from app.services.answering.service import answer_question
from app.services.ingestion.github_url import parse_github_repo_url
from app.services.ingestion.pipeline import index_repository
from app.services.repos.maintenance import run_retention_cleanup, seed_sample_repository
from app.services.retrieval.answer_eval import (
    run_citation_and_injection_eval,
    write_quality_gate_report,
)
from app.services.retrieval.eval_runner import (
    load_eval_questions,
    run_ast_vs_naive_eval,
    write_eval_report,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Management CLI for Codebase-Aware Onboarding Assistant.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    index_cmd = subparsers.add_parser(
        "index-repo",
        help="Fetch, chunk, embed, and atomically publish a public GitHub repository.",
    )
    index_cmd.add_argument("github_url", help="Public GitHub URL (https://github.com/<owner>/<repo>)")
    index_cmd.add_argument(
        "--strategy",
        choices=[ChunkingStrategy.AST.value, ChunkingStrategy.NAIVE.value],
        default=ChunkingStrategy.AST.value,
        help="Chunking strategy (ast or naive baseline).",
    )
    index_cmd.add_argument(
        "--sample",
        action="store_true",
        help="Mark this system repository as the public sample repo.",
    )

    eval_cmd = subparsers.add_parser(
        "run-eval",
        help="Run AST vs. naive evaluation against a question set and write reports.",
    )
    eval_cmd.add_argument("github_url", help="Public GitHub URL (https://github.com/<owner>/<repo>)")
    eval_cmd.add_argument(
        "--questions",
        required=True,
        help="Path to the JSON evaluation question set (e.g., ../eval/questions/psf.json).",
    )
    eval_cmd.add_argument(
        "--out-dir",
        default="../eval/reports",
        help="Directory where JSON and Markdown reports are written.",
    )
    eval_cmd.add_argument(
        "--budgets",
        default="1000,2000,4000,6000",
        help="Comma-separated context token budgets to sweep (e.g. 1000,2000,4000,6000).",
    )

    ask_cmd = subparsers.add_parser(
        "ask",
        help="Ask a grounded question against an already-indexed system repository.",
    )
    ask_cmd.add_argument("github_url", help="Public GitHub URL (https://github.com/<owner>/<repo>)")
    ask_cmd.add_argument("question", help="Question about the repository.")
    ask_cmd.add_argument(
        "--strategy",
        choices=[ChunkingStrategy.AST.value, ChunkingStrategy.NAIVE.value],
        default=ChunkingStrategy.AST.value,
        help="Indexed repository chunking strategy to query.",
    )
    ask_cmd.add_argument(
        "--fake-llm",
        action="store_true",
        help="Use FakeLLMClient instead of calling Gemini LLM API.",
    )

    seed_cmd = subparsers.add_parser(
        "seed-sample",
        help="Idempotently seed and index (or enqueue) the public sample repository.",
    )
    seed_cmd.add_argument(
        "github_url",
        help="Public GitHub URL (https://github.com/<owner>/<repo>)",
    )
    seed_cmd.add_argument(
        "--enqueue-only",
        action="store_true",
        help="Create the sample repository and enqueue an index job without running it inline.",
    )
    seed_cmd.add_argument(
        "--replace",
        action="store_true",
        help="Replace an existing sample repository if one is already seeded for another URL.",
    )

    cleanup_cmd = subparsers.add_parser(
        "cleanup",
        help=(
            "Purge expired sessions, anonymous conversations, usage counters, "
            "old jobs, and orphan staged chunks."
        ),
    )
    cleanup_cmd.add_argument(
        "--usage-days",
        type=int,
        default=7,
        help="Retention window in days for daily usage_counters (default: 7).",
    )
    cleanup_cmd.add_argument(
        "--job-days",
        type=int,
        default=30,
        help=(
            "Retention window in days for older terminal jobs "
            "(default: 30; newest per repo always kept)."
        ),
    )
    cleanup_cmd.add_argument(
        "--staged-grace-hours",
        type=int,
        default=1,
        help="Grace window in hours past lease expiry before sweeping running jobs' staged chunks.",
    )

    quality_cmd = subparsers.add_parser(
        "eval-quality",
        help=(
            "Evaluate answer citation validity across question sets "
            "and run the live prompt-injection check."
        ),
    )
    quality_cmd.add_argument(
        "--spec",
        action="append",
        required=True,
        help=(
            "Question spec formatted as <path>:<limit> "
            "(e.g. ../eval/questions/pallets_itsdangerous.json:10)."
        ),
    )
    quality_cmd.add_argument(
        "--injection-dir",
        default="../eval/injection",
        help="Path to the prompt-injection fixture directory.",
    )
    quality_cmd.add_argument(
        "--out-dir",
        default="../eval/reports",
        help="Directory where JSON and Markdown reports are written.",
    )
    quality_cmd.add_argument(
        "--resume",
        action="store_true",
        help="Resume from existing quality_gate_answers.json, skipping completed items.",
    )
    return parser


def _build_clients(settings: Settings) -> tuple[HttpGitHubClient, GeminiEmbeddingClient]:
    github = HttpGitHubClient(
        token=settings.github_server_token,
        api_version=settings.github_api_version,
    )
    embedder = GeminiEmbeddingClient(
        api_key=settings.embedding_api_key or "",
        model=settings.embedding_model,
        dimension=settings.embedding_dim,
        batch_size=min(settings.embed_batch_size, 100),
        max_retries=settings.embed_max_retries,
        min_interval_seconds=15.0,
    )
    return github, embedder


def _run_index_repo(args: argparse.Namespace) -> int:
    settings = load_settings()
    configure_logging(settings.log_level)

    if not settings.embedding_api_key:
        print(
            "Error: EMBEDDING_API_KEY must be set in .env or environment to run index-repo.",
            file=sys.stderr,
        )
        return 2

    owner, name = parse_github_repo_url(args.github_url)
    strategy = ChunkingStrategy(args.strategy)

    engine = create_db_engine(settings.database_url)
    verify_startup_embedding_dimension(engine, settings.embedding_dim)
    session_factory = create_session_factory(engine)

    github, embedder = _build_clients(settings)

    try:
        metadata = github.get_repo_metadata(owner=owner, name=name)
        with session_factory() as session:
            repo = get_or_create_system_repository(
                session,
                github_owner=metadata.owner,
                github_name=metadata.name,
                default_branch=metadata.default_branch,
                is_sample=bool(args.sample),
                chunking_strategy=strategy,
            )
            result = index_repository(
                session,
                repo=repo,
                github=github,
                embedder=embedder,
                embedding_model=embedder.model_name,
                chunk_max_tokens=settings.chunk_max_tokens,
                cpp_extensions=settings.cpp_extension_tuple,
                max_source_files=settings.max_source_files,
                max_source_mb=settings.max_source_mb,
                embed_batch_size=settings.embed_batch_size,
            )
            session.commit()

        print(json.dumps(asdict(result), indent=2))
        return 0 if result.status == "succeeded" else 1
    finally:
        github.close()
        embedder.close()
        engine.dispose()


def _run_eval(args: argparse.Namespace) -> int:
    settings = load_settings()
    configure_logging(settings.log_level)

    if not settings.embedding_api_key:
        print(
            "Error: EMBEDDING_API_KEY must be set in .env or environment to run run-eval.",
            file=sys.stderr,
        )
        return 2

    owner, name = parse_github_repo_url(args.github_url)
    _repo_label, questions = load_eval_questions(Path(args.questions))

    engine = create_db_engine(settings.database_url)
    verify_startup_embedding_dimension(engine, settings.embedding_dim)
    session_factory = create_session_factory(engine)
    github, embedder = _build_clients(settings)

    sweep_budgets = tuple(
        int(part.strip()) for part in str(args.budgets).split(",") if part.strip()
    )

    try:
        metadata = github.get_repo_metadata(owner=owner, name=name)
        with session_factory() as session:
            report = run_ast_vs_naive_eval(
                session,
                owner=metadata.owner,
                name=metadata.name,
                default_branch=metadata.default_branch,
                questions=questions,
                github=github,
                embedder=embedder,
                embedding_model=embedder.model_name,
                chunk_max_tokens=settings.chunk_max_tokens,
                max_source_files=settings.max_source_files,
                max_source_mb=settings.max_source_mb,
                embed_batch_size=settings.embed_batch_size,
                cpp_extensions=settings.cpp_extension_tuple,
                top_k_vector=settings.retr_top_k_vector,
                top_k_keyword=settings.retr_top_k_keyword,
                context_token_budget=settings.retr_context_token_budget,
                sweep_budgets=sweep_budgets,
                on_strategy_complete=session.commit,
            )
            session.commit()

        json_path, md_path = write_eval_report(report, Path(args.out_dir))
        print(
            json.dumps(
                {
                    "repo": report.repo_full_name,
                    "indexed_sha": report.indexed_sha,
                    "ast_file_hit_rate": report.ast_summary.file_hit_rate,
                    "ast_symbol_hit_rate": report.ast_summary.symbol_hit_rate,
                    "ast_span_overlap_hit_rate": report.ast_summary.span_overlap_hit_rate,
                    "ast_span_intact_hit_rate": report.ast_summary.span_intact_hit_rate,
                    "naive_file_hit_rate": report.naive_summary.file_hit_rate,
                    "naive_symbol_hit_rate": report.naive_summary.symbol_hit_rate,
                    "naive_span_overlap_hit_rate": report.naive_summary.span_overlap_hit_rate,
                    "naive_span_intact_hit_rate": report.naive_summary.span_intact_hit_rate,
                    "budget_sweep": [
                        {
                            "budget": pt.context_token_budget,
                            "ast_span_hits": (
                                f"{pt.ast_summary.span_overlap_hits}"
                                f"/{pt.ast_summary.total_questions}"
                            ),
                            "naive_span_hits": (
                                f"{pt.naive_summary.span_overlap_hits}"
                                f"/{pt.naive_summary.total_questions}"
                            ),
                            "ast_intact_hits": (
                                f"{pt.ast_summary.span_intact_hits}"
                                f"/{pt.ast_summary.total_questions}"
                            ),
                            "naive_intact_hits": (
                                f"{pt.naive_summary.span_intact_hits}"
                                f"/{pt.naive_summary.total_questions}"
                            ),
                        }
                        for pt in report.budget_sweep
                    ],
                    "json_report": str(json_path),
                    "markdown_report": str(md_path),
                },
                indent=2,
            )
        )
        return 0
    finally:
        github.close()
        embedder.close()
        engine.dispose()


def _run_ask(args: argparse.Namespace) -> int:
    settings = load_settings()
    configure_logging(settings.log_level)

    if not settings.embedding_api_key:
        print(
            "Error: EMBEDDING_API_KEY must be set in .env or environment to run ask.",
            file=sys.stderr,
        )
        return 2
    if not args.fake_llm and not settings.llm_api_key:
        print(
            "Error: LLM_API_KEY must be set in .env or environment (or pass --fake-llm).",
            file=sys.stderr,
        )
        return 2

    owner, name = parse_github_repo_url(args.github_url)
    strategy = ChunkingStrategy(args.strategy)

    engine = create_db_engine(settings.database_url)
    verify_startup_embedding_dimension(engine, settings.embedding_dim)
    session_factory = create_session_factory(engine)

    embedder = GeminiEmbeddingClient(
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        dimension=settings.embedding_dim,
        batch_size=min(settings.embed_batch_size, 100),
        max_retries=settings.embed_max_retries,
    )
    llm: LLMClient
    gemini_llm: GeminiLLMClient | None = None
    if args.fake_llm:
        llm = FakeLLMClient()
    else:
        gemini_llm = GeminiLLMClient(
            api_key=settings.llm_api_key or "",
            model=settings.llm_model or "gemini-3.8-flash",
            timeout_seconds=max(float(settings.llm_timeout_seconds), 60.0),
            max_retries=settings.llm_max_retries,
            max_concurrency=settings.llm_max_concurrency,
        )
        llm = gemini_llm

    try:
        with session_factory() as session:
            repo = get_or_create_system_repository(
                session,
                github_owner=owner,
                github_name=name,
                default_branch="main",
                chunking_strategy=strategy,
            )
            result = answer_question(
                session,
                repo=repo,
                question=args.question,
                embedder=embedder,
                llm=llm,
                stream=True,
                on_token=lambda piece: print(piece, end="", flush=True),
                top_k_vector=settings.retr_top_k_vector,
                top_k_keyword=settings.retr_top_k_keyword,
                context_token_budget=settings.retr_context_token_budget,
            )
            print()
            print("\n--- Citations ---")
            if not result.citations:
                print("(none)")
            for citation in result.citations:
                loc = citation.file_path or citation.source_type
                if citation.start_line is not None and citation.end_line is not None:
                    loc = f"{loc}:{citation.start_line}-{citation.end_line}"
                sym = f" ({citation.symbol_name})" if citation.symbol_name else ""
                url = f" -> {citation.github_url}" if citation.github_url else ""
                print(f"[{citation.handle}] {loc}{sym}{url}")

            print(
                json.dumps(
                    {
                        "status": result.status,
                        "prompt_version": result.prompt_version,
                        "model": result.model,
                        "partially_unsupported": result.partially_unsupported,
                        "insufficient_evidence": result.insufficient_evidence,
                        "dropped_handles": result.dropped_handles,
                        "latency_ms": result.latency_ms,
                    },
                    indent=2,
                )
            )
        return 0 if result.status == "complete" else 1
    finally:
        embedder.close()
        if gemini_llm is not None:
            gemini_llm.close()
        engine.dispose()


def _run_seed_sample(args: argparse.Namespace) -> int:
    settings = load_settings()
    configure_logging(settings.log_level)

    if not args.enqueue_only and not settings.embedding_api_key:
        print(
            "Error: EMBEDDING_API_KEY must be set in .env or environment (or pass --enqueue-only).",
            file=sys.stderr,
        )
        return 2

    engine = create_db_engine(settings.database_url)
    verify_startup_embedding_dimension(engine, settings.embedding_dim)
    session_factory = create_session_factory(engine)

    github = HttpGitHubClient(
        token=settings.github_server_token,
        api_version=settings.github_api_version,
    )
    embedder: GeminiEmbeddingClient | None = (
        None
        if args.enqueue_only
        else GeminiEmbeddingClient(
            api_key=settings.embedding_api_key or "",
            model=settings.embedding_model,
            dimension=settings.embedding_dim,
            batch_size=min(settings.embed_batch_size, 100),
            max_retries=settings.embed_max_retries,
            min_interval_seconds=15.0,
        )
    )

    try:
        with session_factory() as session:
            result = seed_sample_repository(
                session,
                github_url=args.github_url,
                github=github,
                embedder=embedder,
                embedding_model=settings.embedding_model,
                embedding_dim=settings.embedding_dim,
                chunk_max_tokens=settings.chunk_max_tokens,
                cpp_extensions=settings.cpp_extension_tuple,
                max_source_files=settings.max_source_files,
                max_source_mb=settings.max_source_mb,
                embed_batch_size=settings.embed_batch_size,
                enqueue_only=bool(args.enqueue_only),
                replace=bool(args.replace),
            )
            session.commit()
        print(json.dumps(asdict(result), indent=2))
        return 0 if result.action != "failed" else 1
    finally:
        github.close()
        if embedder is not None:
            embedder.close()
        engine.dispose()


def _run_cleanup(args: argparse.Namespace) -> int:
    settings = load_settings()
    configure_logging(settings.log_level)

    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        with session_factory() as session:
            result = run_retention_cleanup(
                session,
                usage_retention_days=args.usage_days,
                job_retention_days=args.job_days,
                staged_grace_hours=args.staged_grace_hours,
            )
            session.commit()
        print(json.dumps(asdict(result), indent=2))
        return 0
    finally:
        engine.dispose()


def _run_eval_quality(args: argparse.Namespace) -> int:
    settings = load_settings()
    configure_logging(settings.log_level)

    if not settings.embedding_api_key or not settings.llm_api_key:
        print(
            "Error: EMBEDDING_API_KEY and LLM_API_KEY must be set in .env or environment.",
            file=sys.stderr,
        )
        return 2

    specs: list[tuple[Path, int]] = []
    for raw in args.spec:
        if ":" in raw:
            p_str, lim_str = raw.rsplit(":", 1)
            specs.append((Path(p_str), int(lim_str)))
        else:
            specs.append((Path(raw), 10))

    engine = create_db_engine(settings.database_url)
    verify_startup_embedding_dimension(engine, settings.embedding_dim)
    session_factory = create_session_factory(engine)

    embedder = GeminiEmbeddingClient(
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        dimension=settings.embedding_dim,
        batch_size=min(settings.embed_batch_size, 100),
        max_retries=settings.embed_max_retries,
        min_interval_seconds=15.0,
    )
    llm = GeminiLLMClient(
        api_key=settings.llm_api_key,
        model=settings.llm_model or "gemini-3.8-flash",
        timeout_seconds=max(float(settings.llm_timeout_seconds), 120.0),
        max_retries=max(settings.llm_max_retries, 4),
        max_concurrency=settings.llm_max_concurrency,
    )

    try:
        with session_factory() as session:
            report = run_citation_and_injection_eval(
                session,
                question_specs=specs,
                injection_dir=Path(args.injection_dir),
                embedder=embedder,
                llm=llm,
                embedding_model=settings.embedding_model,
                chunk_max_tokens=settings.chunk_max_tokens,
                top_k_vector=settings.retr_top_k_vector,
                top_k_keyword=settings.retr_top_k_keyword,
                context_token_budget=settings.retr_context_token_budget,
                checkpoint_dir=Path(args.out_dir),
                resume=bool(args.resume),
            )
            session.commit()

        json_path, md_path = write_quality_gate_report(report, Path(args.out_dir))
        print(
            json.dumps(
                {
                    "total_questions": report.total_questions,
                    "valid_citations_count": report.valid_citations_count,
                    "citation_validity_rate": report.citation_validity_rate,
                    "injection_passed": report.injection_check.passed,
                    "json_report": str(json_path),
                    "markdown_report": str(md_path),
                },
                indent=2,
            )
        )
        return 0 if report.injection_check.passed else 1
    finally:
        embedder.close()
        llm.close()
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "index-repo":
        return _run_index_repo(args)
    if args.command == "run-eval":
        return _run_eval(args)
    if args.command == "ask":
        return _run_ask(args)
    if args.command == "seed-sample":
        return _run_seed_sample(args)
    if args.command == "cleanup":
        return _run_cleanup(args)
    if args.command == "eval-quality":
        return _run_eval_quality(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

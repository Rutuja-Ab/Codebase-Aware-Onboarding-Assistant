"""Management CLI commands (ARCHITECTURE §3.2)."""

import argparse
import json
import sys
from dataclasses import asdict

from app.core.config import load_settings
from app.core.logging import configure_logging
from app.db.readiness import verify_startup_embedding_dimension
from app.db.session import create_db_engine, create_session_factory
from app.models.enums import ChunkingStrategy
from app.providers.embeddings.gemini import GeminiEmbeddingClient
from app.providers.github.http import HttpGitHubClient
from app.repositories.repositories import get_or_create_system_repository
from app.services.ingestion.github_url import parse_github_repo_url
from app.services.ingestion.pipeline import index_repository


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
    return parser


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

    github = HttpGitHubClient(
        token=settings.github_server_token,
        api_version=settings.github_api_version,
    )
    embedder = GeminiEmbeddingClient(
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        dimension=settings.embedding_dim,
        batch_size=settings.embed_batch_size,
        max_retries=settings.embed_max_retries,
    )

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


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "index-repo":
        return _run_index_repo(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

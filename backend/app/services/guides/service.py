"""Onboarding guide generation, checkpoint resume, pruning, and HTTP services (FR-6, API §7.6)."""

import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import ConflictError, ErrorCode, NotFoundError
from app.models.citation import Citation
from app.models.enums import (
    JobStage,
    JobStatus,
    JobType,
    RepoStatus,
    UsageLimitType,
    UsageSubjectType,
)
from app.models.job import Job
from app.models.onboarding_guide import OnboardingGuide
from app.models.repository import Repository
from app.providers.embeddings.base import EmbeddingClient
from app.providers.errors import ProviderError
from app.providers.llm.base import LLMClient
from app.repositories.citations import CitationCreateInput, create_citations_for_guide
from app.repositories.guides import (
    complete_guide_and_prune,
    create_onboarding_guide,
    get_complete_guide_for_owner,
    get_guide_by_id_unscoped,
    get_max_citation_ordinal_for_guide,
    get_next_guide_version,
    list_citations_for_guide,
    list_complete_guides_for_owner,
)
from app.repositories.jobs import (
    claim_next_queued_job,
    create_job,
    has_active_job_for_repo,
    update_job_stage,
)
from app.repositories.repositories import get_repository_by_id_unscoped, repository_exists
from app.schemas.conversations import CitationSummary
from app.schemas.guides import (
    CreateGuideResponse,
    GuideDetailResponse,
    GuideListResponse,
    GuideSummary,
)
from app.services.answering.citations import (
    ValidatedCitation,
    build_citation_label,
    build_github_url,
    validate_citations,
)
from app.services.answering.prompts import build_guide_section_prompts
from app.services.auth.identity import (
    CallerIdentity,
    authorize_repo_owner,
    require_authenticated_user,
)
from app.services.guides.sections import GUIDE_SECTIONS
from app.services.repos.service import build_job_summary
from app.services.retrieval.service import retrieve_context
from app.services.usage.service import refund_daily_quota, reserve_daily_quota
from app.worker.runner import RepositoryDeletedCancellation, run_job_stages

logger = logging.getLogger(__name__)
_INSUFFICIENT_SECTION_TEXT = (
    "Insufficient evidence in the indexed repository context to populate this section."
)
_MAX_COMPLETE_GUIDES = 3
_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True, slots=True)
class GuideRunResult:
    """Summary returned after executing a guide generation job."""

    job_id: str
    guide_id: str
    status: str
    sections_completed: int
    citations_created: int
    refunded_quota: bool
    error_code: str | None = None
    error_detail: str | None = None


def _to_guide_summary(guide: OnboardingGuide) -> GuideSummary:
    return GuideSummary(
        id=guide.id,
        repo_id=guide.repo_id,
        version=guide.version,
        indexed_sha=guide.indexed_sha,
        status=guide.status,
        created_at=guide.created_at,
        completed_at=guide.completed_at,
    )


def _to_citation_summary(citation: Citation, *, repo: Repository) -> CitationSummary:
    return CitationSummary(
        id=citation.id,
        ordinal=citation.ordinal,
        label=citation.label,
        source_type=citation.source_type,
        file_path=citation.file_path,
        start_line=citation.start_line,
        end_line=citation.end_line,
        commit_sha=citation.commit_sha,
        issue_number=citation.issue_number,
        github_url=build_github_url(
            repo_owner=repo.github_owner,
            repo_name=repo.github_name,
            indexed_sha=repo.indexed_sha,
            source_type=citation.source_type,
            file_path=citation.file_path,
            start_line=citation.start_line,
            end_line=citation.end_line,
            commit_sha=citation.commit_sha,
            issue_number=citation.issue_number,
        ),
    )


def renumber_section_citations(
    text: str,
    citations: list[ValidatedCitation],
    *,
    ordinal_offset: int,
) -> tuple[str, list[CitationCreateInput]]:
    """Re-number validated section handles sequentially from ordinal_offset + 1."""
    if not citations:
        return text, []

    handle_to_global: dict[int, int] = {}
    citation_inputs: list[CitationCreateInput] = []
    for idx, cit in enumerate(citations, start=1):
        global_ordinal = ordinal_offset + idx
        handle_to_global[cit.handle] = global_ordinal
        citation_inputs.append(
            CitationCreateInput(
                ordinal=global_ordinal,
                label=cit.label
                or build_citation_label(
                    source_type=cit.source_type,
                    file_path=cit.file_path,
                    start_line=cit.start_line,
                    end_line=cit.end_line,
                    symbol_name=cit.symbol_name,
                    commit_sha=cit.commit_sha,
                    issue_number=cit.issue_number,
                ),
                source_type=cit.source_type,
                file_path=cit.file_path,
                start_line=cit.start_line,
                end_line=cit.end_line,
                commit_sha=cit.commit_sha,
                issue_number=cit.issue_number,
                snippet=cit.snippet,
            )
        )

    renumbered_text = re.sub(
        r"\[(\d+)\]",
        lambda match: (
            f"[{handle_to_global[int(match.group(1))]}]"
            if int(match.group(1)) in handle_to_global
            else ""
        ),
        text,
    )
    return renumbered_text, citation_inputs


def _completed_section_titles(content_md: str) -> set[str]:
    titles: set[str] = set()
    for line in content_md.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            titles.add(stripped[3:].strip())
    return titles


def enqueue_guide_generation(
    session: Session,
    *,
    repo_id: uuid.UUID,
    caller: CallerIdentity,
    max_guides_per_day: int,
) -> CreateGuideResponse:
    """Validate owner preconditions, reserve quota, create guide & queued job (API §7.6)."""
    user_id = require_authenticated_user(caller)
    repo = authorize_repo_owner(session, repo_id=repo_id, caller=caller)

    if repo.status != RepoStatus.READY.value or not repo.indexed_sha:
        raise ConflictError(
            code=ErrorCode.REPO_NOT_READY,
            message="Repository must finish indexing before generating an onboarding guide.",
        )

    if has_active_job_for_repo(session, repo_id=repo.id):
        raise ConflictError(
            code=ErrorCode.JOB_IN_PROGRESS,
            message="A background job is already in progress for this repository.",
        )

    reserve_daily_quota(
        session,
        subject_type=UsageSubjectType.USER,
        subject_id=str(user_id),
        limit_type=UsageLimitType.GUIDE,
        limit=max_guides_per_day,
    )

    version = get_next_guide_version(session, repo_id=repo.id)
    guide = create_onboarding_guide(
        session,
        repo_id=repo.id,
        version=version,
        indexed_sha=repo.indexed_sha,
    )
    job = create_job(
        session,
        repo_id=repo.id,
        job_type=JobType.GUIDE,
        target_sha=repo.indexed_sha,
        guide_id=guide.id,
    )
    return CreateGuideResponse(
        guide=_to_guide_summary(guide),
        job=build_job_summary(job, is_latest=True),
    )


def list_repo_guides(
    session: Session,
    *,
    repo_id: uuid.UUID,
    caller: CallerIdentity,
) -> GuideListResponse:
    """List complete onboarding guide versions (latest 3) for an owned repository."""
    user_id = require_authenticated_user(caller)
    repo = authorize_repo_owner(session, repo_id=repo_id, caller=caller)
    rows = list_complete_guides_for_owner(
        session,
        repo_id=repo.id,
        owner_user_id=user_id,
        limit=_MAX_COMPLETE_GUIDES,
    )
    return GuideListResponse(items=[_to_guide_summary(item) for item in rows])


def get_guide_detail_for_owner(
    session: Session,
    *,
    guide_id: uuid.UUID,
    caller: CallerIdentity,
) -> GuideDetailResponse:
    """Return full guide content and citations for owner (404 while generating)."""
    user_id = require_authenticated_user(caller)
    found = get_complete_guide_for_owner(session, guide_id=guide_id, owner_user_id=user_id)
    if found is None:
        raise NotFoundError("Guide not found")
    guide, repo = found
    citations = list_citations_for_guide(session, guide_id=guide.id)
    return GuideDetailResponse(
        **_to_guide_summary(guide).model_dump(),
        content_md=guide.content_md,
        citations=[_to_citation_summary(cit, repo=repo) for cit in citations],
    )


def build_guide_markdown_download(
    session: Session,
    *,
    guide_id: uuid.UUID,
    caller: CallerIdentity,
) -> tuple[str, str]:
    """Return (sanitized_filename, self_contained_markdown_with_sources) for download."""
    user_id = require_authenticated_user(caller)
    found = get_complete_guide_for_owner(session, guide_id=guide_id, owner_user_id=user_id)
    if found is None:
        raise NotFoundError("Guide not found")
    guide, repo = found
    citations = list_citations_for_guide(session, guide_id=guide.id)

    raw_slug = f"{repo.github_owner}-{repo.github_name}-guide-v{guide.version}.md"
    safe_filename = _FILENAME_SAFE_RE.sub("-", raw_slug).strip(".-") or "onboarding-guide.md"

    parts = [
        f"# {repo.github_owner}/{repo.github_name} Onboarding Guide (v{guide.version})",
        f"_Indexed commit: `{guide.indexed_sha[:7]}` (`{guide.indexed_sha}`)_",
        guide.content_md.strip(),
    ]
    if citations:
        source_lines = ["## Sources", ""]
        for cit in citations:
            url = build_github_url(
                repo_owner=repo.github_owner,
                repo_name=repo.github_name,
                indexed_sha=guide.indexed_sha,
                source_type=cit.source_type,
                file_path=cit.file_path,
                start_line=cit.start_line,
                end_line=cit.end_line,
                commit_sha=cit.commit_sha,
                issue_number=cit.issue_number,
            )
            if url:
                source_lines.append(f"- [{cit.ordinal}] `{cit.label}` — {url}")
            else:
                source_lines.append(f"- [{cit.ordinal}] `{cit.label}`")
        parts.append("\n".join(source_lines))

    return safe_filename, "\n\n".join(part for part in parts if part) + "\n"


def generate_onboarding_guide(
    session: Session,
    *,
    repo: Repository,
    guide: OnboardingGuide,
    job: Job,
    embedder: EmbeddingClient,
    llm: LLMClient,
    top_k_vector: int = 12,
    top_k_keyword: int = 12,
    top_k_symbol: int = 12,
    section_token_budget: int = 3000,
    cancellation_check: Callable[[], bool] | None = None,
    commit_progress: bool = False,
) -> GuideRunResult:
    """Execute sequential guide sections with per-section resume, citations, and pruning."""
    citations_created = 0
    last_provider_is_transient = True

    def _abort_if_canceled() -> None:
        if cancellation_check is not None:
            if cancellation_check():
                raise RepositoryDeletedCancellation()
            return
        if not repository_exists(session, repo_id=repo.id):
            raise RepositoryDeletedCancellation()

    def _stage_generate_sections() -> None:
        nonlocal citations_created
        completed_titles = _completed_section_titles(guide.content_md)
        current_offset = get_max_citation_ordinal_for_guide(session, guide_id=guide.id)
        total_sections = len(GUIDE_SECTIONS)
        done_count = len([sec for sec in GUIDE_SECTIONS if sec.title in completed_titles])
        update_job_stage(
            session,
            job=job,
            stage=JobStage.GUIDE,
            progress_done=done_count,
            progress_total=total_sections,
        )
        if commit_progress:
            session.commit()

        for section in GUIDE_SECTIONS:
            _abort_if_canceled()
            if section.title in completed_titles:
                continue

            context = retrieve_context(
                session,
                repo_id=repo.id,
                query=section.retrieval_query,
                embedder=embedder,
                top_k_vector=top_k_vector,
                top_k_keyword=top_k_keyword,
                top_k_symbol=top_k_symbol,
                context_token_budget=section_token_budget,
                source_types=section.source_types,
            )

            if not context.items:
                section_body = _INSUFFICIENT_SECTION_TEXT
                citation_inputs: list[CitationCreateInput] = []
            else:
                sys_prompt, usr_prompt = build_guide_section_prompts(
                    section_title=section.title,
                    section_objective=section.objective,
                    context=context,
                )
                try:
                    llm_resp = llm.generate(system_prompt=sys_prompt, user_prompt=usr_prompt)
                except ProviderError as exc:
                    nonlocal last_provider_is_transient
                    last_provider_is_transient = exc.is_transient
                    raise
                validated = validate_citations(
                    llm_resp.text,
                    context,
                    repo_owner=repo.github_owner,
                    repo_name=repo.github_name,
                    indexed_sha=guide.indexed_sha,
                )
                section_body, citation_inputs = renumber_section_citations(
                    validated.text.strip(),
                    validated.citations,
                    ordinal_offset=current_offset,
                )
                if not section_body:
                    section_body = _INSUFFICIENT_SECTION_TEXT

            _abort_if_canceled()
            section_block = f"## {section.title}\n\n{section_body}"
            guide.content_md = (
                f"{guide.content_md.rstrip()}\n\n{section_block}"
                if guide.content_md.strip()
                else section_block
            )
            if citation_inputs:
                create_citations_for_guide(
                    session,
                    guide_id=guide.id,
                    items=citation_inputs,
                )
                citations_created += len(citation_inputs)
                current_offset += len(citation_inputs)

            completed_titles.add(section.title)
            done_count += 1
            update_job_stage(
                session,
                job=job,
                stage=JobStage.GUIDE,
                progress_done=done_count,
                progress_total=total_sections,
            )
            if commit_progress:
                session.commit()

        _abort_if_canceled()
        complete_guide_and_prune(
            session,
            guide=guide,
            job=job,
            max_complete_versions=_MAX_COMPLETE_GUIDES,
        )

    try:
        completed_job = run_job_stages(
            session,
            job=job,
            stages=[(JobStage.GUIDE, _stage_generate_sections)],
        )
    except RepositoryDeletedCancellation:
        session.rollback()
        return GuideRunResult(
            job_id=str(job.id),
            guide_id=str(guide.id),
            status="canceled",
            sections_completed=len(_completed_section_titles(guide.content_md)),
            citations_created=citations_created,
            refunded_quota=False,
        )

    refunded_quota = False
    if completed_job.status == JobStatus.FAILED.value:
        no_section_produced = not guide.content_md.strip()
        permanent_failure = (not last_provider_is_transient) or (
            completed_job.attempt >= completed_job.max_attempts
        )
        if no_section_produced and permanent_failure and repo.owner_user_id is not None:
            refund_daily_quota(
                session,
                subject_type=UsageSubjectType.USER,
                subject_id=str(repo.owner_user_id),
                limit_type=UsageLimitType.GUIDE,
            )
            refunded_quota = True

    return GuideRunResult(
        job_id=str(completed_job.id),
        guide_id=str(guide.id),
        status=completed_job.status,
        sections_completed=len(_completed_section_titles(guide.content_md)),
        citations_created=citations_created,
        refunded_quota=refunded_quota,
        error_code=completed_job.error_code,
        error_detail=completed_job.error_detail,
    )


def process_next_guide_job(
    session_factory: sessionmaker[Session],
    *,
    worker_id: str,
    embedder: EmbeddingClient,
    llm: LLMClient,
    lease_seconds: int = 300,
    cancellation_check: Callable[[], bool] | None = None,
) -> GuideRunResult | None:
    """Claim one queued guide job and execute it with durable section checkpoints."""
    with session_factory() as session:
        job = claim_next_queued_job(
            session,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            job_types=[JobType.GUIDE.value],
        )
        if job is None:
            session.rollback()
            return None

        repo = get_repository_by_id_unscoped(session, repo_id=job.repo_id)
        guide = (
            get_guide_by_id_unscoped(session, guide_id=job.guide_id)
            if job.guide_id is not None
            else None
        )
        if repo is None or guide is None:
            session.rollback()
            return None
        session.commit()

        def _is_deleted() -> bool:
            if cancellation_check is not None and cancellation_check():
                return True
            with session_factory() as check_session:
                return not repository_exists(check_session, repo_id=repo.id)

        result = generate_onboarding_guide(
            session,
            repo=repo,
            guide=guide,
            job=job,
            embedder=embedder,
            llm=llm,
            cancellation_check=_is_deleted,
            commit_progress=True,
        )
        if result.status != "canceled":
            session.commit()
        return result

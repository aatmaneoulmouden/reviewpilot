"""Real-mode preflight and the local SEC-004 admission ledger."""

from contextlib import contextmanager
import fcntl
import json
import math
import os
from pathlib import Path
import re
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import create_engine, func, select, URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_review_protection_settings, ReviewAISettings
from app.database import Base
from app.models import PullRequest, Repository, Review, ReviewStatus
from app.reviews.provider import INSTRUCTIONS, REPOSITORY_INSTRUCTIONS, MAX_OUTPUT_TOKENS
from app.reviews.quotas import release_invocation, reserve_invocation
from app.reviews.results import ReviewOutputV2, ReviewProcessingError
from app.security.screening import Screening
from evaluation.dataset import digest
from evaluation.runner import CONFIGURATION, version_info
from evaluation.snapshot import SETTINGS as CONTEXT_SETTINGS

STATE = Path(__file__).parent / ".local"
INSTALLATION_ID = 1


def preflight(args, manifest, scenarios):
    configured = os.getenv("OPENAI_REVIEW_MODEL", "").strip()
    if (not args.model or args.model != configured or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", configured)
            or Screening().text(configured).detected):
        raise ValueError("Select the explicitly configured review model using --model")
    if (not args.run_id or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}", args.run_id)
            or Screening().text(args.run_id).detected or args.expected_count != len(scenarios)):
        raise ValueError("Specify a safe run ID and the exact scenario count")
    timeout = float(os.getenv("OPENAI_REVIEW_TIMEOUT_SECONDS", "60"))
    if not math.isfinite(timeout) or not 1 <= timeout <= 120:
        raise ValueError("Invalid review timeout")
    quota = get_review_protection_settings()
    if quota.quota_limit < len(scenarios):
        raise ValueError("Configured quota cannot accommodate the pilot in one window")
    prices = args.prices
    if prices is not None and any(not math.isfinite(price) or not 0 <= price <= 1e6 for price in prices):
        raise ValueError("Invalid price")
    settings = ReviewAISettings("", configured, timeout)
    configuration = getattr(args, "review_configuration", CONFIGURATION)
    repository_aware = configuration == "repository-aware"
    instructions = REPOSITORY_INSTRUCTIONS if repository_aware else INSTRUCTIONS
    # Byte-based planning allowance across the screened request plus protocol overhead.
    input_allowance = 0
    for scenario in scenarios:
        context, _ = scenario.fixture.context()
        screen = Screening()
        source = json.loads(context)
        screen.tree(source)
        encoded = json.dumps(screen.tree(source), ensure_ascii=False).encode()
        input_allowance += len(encoded) + len(instructions.encode()) + len(
            json.dumps(ReviewOutputV2.model_json_schema()).encode()) + 2048
    if repository_aware:
        input_allowance += len(scenarios) * CONTEXT_SETTINGS.max_tokens
    output_allowance = len(scenarios) * MAX_OUTPUT_TOKENS
    plan = {
        **version_info(manifest, settings, "real", configuration, validation=getattr(args, "validation", False)),
        "run_id": args.run_id, "scenario_count": len(scenarios), "order_seed": args.seed,
        "quota_limit": quota.quota_limit, "quota_window_seconds": quota.quota_window_seconds,
        "quota_max_concurrent": quota.max_concurrent, "run_parallelism": 1,
        "prices_usd_per_million": prices,
        "input_token_planning_allowance": input_allowance,
        "output_token_cap": output_allowance,
        "estimated_planning_cost_usd": None if prices is None else
        (input_allowance * prices[0] + output_allowance * prices[1]) / 1_000_000,
    }
    return settings, plan, digest(plan)


class LocalAdmission:
    def __init__(self, engine):
        self.engine = engine

    @contextmanager
    def admission(self, run_id, scenario):
        review_id = uuid5(NAMESPACE_URL, f"reviewpilot-evaluation/{run_id}/{scenario.id}")
        reserved = False
        with Session(self.engine, expire_on_commit=False) as db:
            def authorize():
                nonlocal reserved
                if db.get(Review, review_id) is not None:
                    raise ReviewProcessingError("attempt")
                repo = db.get(Repository, uuid5(NAMESPACE_URL, "reviewpilot-evaluation"))
                if repo is None:
                    repo = Repository(id=uuid5(NAMESPACE_URL, "reviewpilot-evaluation"),
                                      github_repository_id=1, owner_login="synthetic", name="pilot",
                                      full_name="synthetic/pilot", github_url="https://example.invalid")
                # PR number only needs to be unique within the synthetic repository.
                number = (db.scalar(select(func.max(PullRequest.number))) or 0) + 1
                pr = PullRequest(repository=repo, number=number, base_branch="main", head_branch="update",
                                 head_sha=scenario.fixture.commit_sha, github_url="https://example.invalid")
                review = Review(id=review_id, pull_request=pr, commit_sha=scenario.fixture.commit_sha,
                                status=ReviewStatus.RUNNING)
                db.add(review)
                try:
                    db.flush()
                    reserve_invocation(db, review, INSTALLATION_ID)
                except SQLAlchemyError:
                    raise ReviewProcessingError("quota_storage") from None
                reserved = True

            try:
                yield authorize
            finally:
                if reserved:
                    try:
                        release_invocation(db, review_id)
                    except SQLAlchemyError:
                        raise ValueError("Local quota ledger could not release its lease") from None


@contextmanager
def live_admission(run_id, *, state=STATE):
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("A real evaluation already holds the local admission lock") from None
        # One explicit approval per run ID, including after interruption.
        with (state / f"approved-{run_id}").open("x"):
            pass
        engine = create_engine(URL.create("sqlite", database=str(state / "quota.sqlite")),
                               hide_parameters=True)
        try:
            Base.metadata.create_all(engine)
            yield LocalAdmission(engine)
        finally:
            engine.dispose()

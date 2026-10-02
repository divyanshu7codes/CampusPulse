"""Operator CLI for colleges and college admins.

Run from backend/ (uses DATABASE_URL like the API):

    python -m app.cli colleges list
    python -m app.cli colleges create --slug <slug> --name "<official name>" --lat <lat> --lng <lng> \
        --policy email_domain --domain <domain> [--domain <domain> ...]
    python -m app.cli colleges create ... --policy join_code --generate-join-code
    python -m app.cli colleges update <slug> [--name ...] [--policy ...] [--domain ... | --clear-domains]
        [--generate-join-code | --join-code-prompt | --clear-join-code] [--lat ... --lng ...] [--activate | --deactivate]
    python -m app.cli admins list [--college <slug>]
    python -m app.cli admins grant <email>
    python -m app.cli admins revoke <email>
    python -m app.cli images analyze [--missing-only] [--college <id|slug>] [--notify]
    python -m app.cli images clip-check

Nothing here guesses a real college or domain: every value is supplied by the operator.
Join codes are stored only as hashes; a generated code is printed once.
Image commands print ids, statuses and counts only: never OCR words or identifier hashes.
Admin grants/revokes that change a role are written to the audit log (actor_type "cli",
no actor account) in the same commit as the change.
"""
import argparse
import getpass
import secrets
import sys

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import audit
from app.db import SessionLocal
from app.models import College, MembershipPolicy, User
from app.security import hash_join_code
from app.tenancy import CODE_POLICIES, DOMAIN_POLICIES, SLUG_PATTERN, normalize_domain, registration_open

JOIN_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I


class CliError(Exception):
    pass


def generate_join_code(length: int = 10) -> str:
    return "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(length))


def _coordinates(lat: float | None, lng: float | None) -> tuple[float, float] | None:
    if lat is None and lng is None:
        return None
    if lat is None or lng is None:
        raise CliError("Pass both --lat and --lng")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise CliError("Coordinates out of range")
    return lat, lng


def _resolve_join_code(args) -> str | None:
    if getattr(args, "generate_join_code", False):
        return generate_join_code()
    if getattr(args, "join_code_prompt", False):
        code = getpass.getpass("Join code (input hidden): ").strip()
        if len(code) < 6:
            raise CliError("Join codes must be at least 6 characters")
        return code
    return None


def _validate_policy(college: College) -> None:
    policy = MembershipPolicy(college.membership_policy)
    if policy in DOMAIN_POLICIES - CODE_POLICIES and not college.allowed_email_domains:
        raise CliError(f"Policy {policy.value} needs at least one --domain")
    if policy in CODE_POLICIES - DOMAIN_POLICIES and not college.join_code_hash:
        raise CliError(f"Policy {policy.value} needs a join code (--generate-join-code or --join-code-prompt)")
    if policy == MembershipPolicy.email_domain_and_join_code and not (college.allowed_email_domains and college.join_code_hash):
        raise CliError("Policy email_domain_and_join_code needs both --domain and a join code")
    if policy == MembershipPolicy.email_domain_or_join_code and not (college.allowed_email_domains or college.join_code_hash):
        raise CliError("Policy email_domain_or_join_code needs --domain and/or a join code")


def _describe(db, college: College) -> str:
    members = db.scalar(select(func.count(User.id)).where(User.college_id == college.id)) or 0
    admins = db.scalar(select(func.count(User.id)).where(User.college_id == college.id, User.is_admin.is_(True))) or 0
    verified = db.scalar(select(func.count(User.id)).where(User.college_id == college.id, User.email_verified_at.is_not(None))) or 0
    return (f"[{college.id}] {college.slug}  \"{college.name}\"  policy={college.membership_policy}  "
            f"domains={','.join(college.allowed_email_domains or []) or '-'}  join_code={'set' if college.join_code_hash else 'none'}  "
            f"center=({college.center_latitude}, {college.center_longitude})  active={college.is_active}  "
            f"registration={'open' if registration_open(college) else 'closed'}  members={members}  verified={verified}  admins={admins}")


def _college_by_slug(db, slug: str) -> College:
    college = db.scalar(select(College).where(College.slug == slug))
    if not college:
        raise CliError(f"No college with slug {slug!r}")
    return college


def colleges_list(db, _args) -> None:
    rows = db.scalars(select(College).order_by(College.id)).all()
    if not rows:
        print("No colleges yet. Create one with: python -m app.cli colleges create --help")
    for college in rows:
        print(_describe(db, college))


def colleges_create(db, args) -> None:
    slug = args.slug.strip().lower()
    if not SLUG_PATTERN.match(slug):
        raise CliError("Slug must be lowercase letters, digits and hyphens")
    coords = _coordinates(args.lat, args.lng)
    if coords is None:
        raise CliError("--lat and --lng (the campus map centre) are required")
    code = _resolve_join_code(args)
    college = College(
        slug=slug, name=args.name.strip(), membership_policy=args.policy,
        allowed_email_domains=sorted({normalize_domain(d) for d in args.domain or []}),
        join_code_hash=hash_join_code(code) if code else None,
        center_latitude=coords[0], center_longitude=coords[1], is_active=True,
    )
    _validate_policy(college)
    db.add(college)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise CliError("A college with that slug or name already exists") from exc
    print("Created " + _describe(db, college))
    if code and args.generate_join_code:
        print(f"Join code (shown once, store it securely): {code}")


def colleges_update(db, args) -> None:
    college = _college_by_slug(db, args.slug)
    if args.name:
        college.name = args.name.strip()
    if args.policy:
        college.membership_policy = args.policy
    if args.clear_domains:
        college.allowed_email_domains = []
    if args.domain:
        college.allowed_email_domains = sorted({normalize_domain(d) for d in args.domain})
    if args.clear_join_code:
        college.join_code_hash = None
    code = _resolve_join_code(args)
    if code:
        college.join_code_hash = hash_join_code(code)
    coords = _coordinates(args.lat, args.lng)
    if coords:
        college.center_latitude, college.center_longitude = coords
    if args.activate:
        college.is_active = True
    if args.deactivate:
        college.is_active = False
    _validate_policy(college)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise CliError("A college with that name already exists") from exc
    print("Updated " + _describe(db, college))
    if code and args.generate_join_code:
        print(f"New join code (shown once, store it securely): {code}")


def admins_list(db, args) -> None:
    query = select(User).where(User.is_admin.is_(True)).order_by(User.college_id, User.email)
    if args.college:
        query = query.where(User.college_id == _college_by_slug(db, args.college).id)
    rows = db.scalars(query).all()
    if not rows:
        print("No admins.")
    for user in rows:
        print(f"{user.email}  college={user.college.slug}  email={'verified' if user.email_verified_at else 'UNVERIFIED'}  (id {user.id})")


def _set_admin(db, email: str, value: bool) -> None:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if not user:
        raise CliError(f"No account with email {email!r}; the person must register first")
    if value and user.email_verified_at is None:
        # There is deliberately no command that marks an email verified.
        raise CliError(f"{user.email} has not verified their college email; admins must verify before they can be granted")
    if value and user.status != "active":
        raise CliError(f"{user.email} is suspended; reactivate the account before granting admin")
    previous = bool(user.is_admin)
    user.is_admin = value
    if previous != value:
        audit.record_event(db, action="admin.grant" if value else "admin.revoke", college_id=user.college_id,
                           target_id=user.id, actor_type="cli",
                           details={"previous_is_admin": previous, "new_is_admin": value, "source": "cli"})
    db.commit()
    verb = "is now an admin of" if value else "is no longer an admin of"
    print(f"{user.email} {verb} {user.college.name} ({user.college.slug}) only")


def admins_grant(db, args) -> None:
    _set_admin(db, args.email, True)


def admins_revoke(db, args) -> None:
    _set_admin(db, args.email, False)


def _college_by_id_or_slug(db, value: str) -> College:
    if value.isdigit():
        college = db.get(College, int(value))
        if not college:
            raise CliError(f"No college with id {value}")
        return college
    return _college_by_slug(db, value)


def images_analyze(db, args) -> None:
    from app.vision import ImageIntelligenceService
    from app.vision.store import backfill
    college = _college_by_id_or_slug(db, args.college) if args.college else None
    service = ImageIntelligenceService()
    print(f"Analyzer {service.analyzer_version}" + (f"; college {college.slug}" if college else "; all colleges"))
    outcomes = backfill(db, college_id=college.id if college else None, missing_only=args.missing_only, service=service,
                        notify=args.notify)
    if not outcomes:
        print("No items with photos.")
    totals: dict[str, int] = {}
    for item_id, outcome in outcomes:
        totals[outcome] = totals.get(outcome, 0) + 1
        print(f"item {item_id}: {outcome}")
    print("Summary: " + (", ".join(f"{name}={count}" for name, count in sorted(totals.items())) or "nothing to do"))


def images_clip_check(_db, _args) -> None:
    """Run one real CLIP inference. Succeeds only if the model actually produced labels and vectors."""
    from io import BytesIO
    from PIL import Image, ImageDraw
    from app.ai import CLIPImageProvider
    from app.config import settings
    from app.vision.attributes import ClipAttributeBackend
    image = Image.new("RGB", (224, 224), "white")
    ImageDraw.Draw(image).rectangle((40, 40, 184, 184), fill=(20, 60, 160))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    try:
        vector, _metadata = CLIPImageProvider().inspect(buffer.getvalue())
        labels = ClipAttributeBackend().labels(buffer.getvalue())
        import torch
    except Exception as exc:
        raise CliError(f"CLIP inference did not run ({type(exc).__name__}): install the optional CLIP build "
                       "and make the model weights available") from exc
    print(f"CLIP inference OK: model={settings.clip_model} torch={torch.__version__} "
          f"cuda={torch.cuda.is_available()} vector_dims={len(vector)} labels={len(labels)}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Manage CampusPulse colleges and college admins.")
    groups = parser.add_subparsers(dest="group", required=True)
    policies = [policy.value for policy in MembershipPolicy]

    colleges = groups.add_parser("colleges").add_subparsers(dest="command", required=True)
    colleges.add_parser("list").set_defaults(handler=colleges_list)

    create = colleges.add_parser("create")
    create.add_argument("--slug", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--lat", type=float, required=True)
    create.add_argument("--lng", type=float, required=True)
    create.add_argument("--policy", choices=policies, required=True)
    create.add_argument("--domain", action="append", help="Allowed email domain; repeat for several")
    code = create.add_mutually_exclusive_group()
    code.add_argument("--generate-join-code", action="store_true")
    code.add_argument("--join-code-prompt", action="store_true", help="Type a join code at a hidden prompt")
    create.set_defaults(handler=colleges_create)

    upd = colleges.add_parser("update")
    upd.add_argument("slug")
    upd.add_argument("--name")
    upd.add_argument("--policy", choices=policies)
    upd.add_argument("--lat", type=float)
    upd.add_argument("--lng", type=float)
    domains = upd.add_mutually_exclusive_group()
    domains.add_argument("--domain", action="append", help="Replace allowed domains; repeat for several")
    domains.add_argument("--clear-domains", action="store_true")
    ucode = upd.add_mutually_exclusive_group()
    ucode.add_argument("--generate-join-code", action="store_true")
    ucode.add_argument("--join-code-prompt", action="store_true")
    ucode.add_argument("--clear-join-code", action="store_true")
    active = upd.add_mutually_exclusive_group()
    active.add_argument("--activate", action="store_true")
    active.add_argument("--deactivate", action="store_true")
    upd.set_defaults(handler=colleges_update)

    admins = groups.add_parser("admins").add_subparsers(dest="command", required=True)
    alist = admins.add_parser("list")
    alist.add_argument("--college")
    alist.set_defaults(handler=admins_list)
    for name, handler in (("grant", admins_grant), ("revoke", admins_revoke)):
        sub = admins.add_parser(name)
        sub.add_argument("email")
        sub.set_defaults(handler=handler)

    images = groups.add_parser("images").add_subparsers(dest="command", required=True)
    analyze = images.add_parser("analyze", help="Analyse stored photos (colours, privacy-filtered OCR, labels)")
    analyze.add_argument("--missing-only", action="store_true",
                         help="Skip items whose current photo already has a finished analysis")
    analyze.add_argument("--college", help="College id or slug; default is every college, one item at a time")
    analyze.add_argument("--notify", action="store_true",
                         help="Also send match notifications for analysed items (off by default: no surprise alerts)")
    analyze.set_defaults(handler=images_analyze)
    clip_check = images.add_parser("clip-check", help="Run one real CLIP inference to prove the optional build works")
    clip_check.set_defaults(handler=images_clip_check)
    return parser


def main(argv: list[str] | None = None, session_factory=SessionLocal) -> int:
    args = build_parser().parse_args(argv)
    with session_factory() as db:
        try:
            args.handler(db, args)
        except (CliError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

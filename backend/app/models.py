from datetime import datetime, timezone
from enum import Enum

from pgvector.sqlalchemy import Vector
from sqlalchemy import (Boolean, CheckConstraint, DateTime, Enum as SqlEnum, Float, ForeignKey, ForeignKeyConstraint, Index,
                        Integer, JSON, String, Text, UniqueConstraint)
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.types import UserDefinedType
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from app.db import Base


class Embedding(TypeDecorator):
    """Use pgvector in PostgreSQL and JSON in lightweight local/test SQLite runs."""
    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(Vector(512) if dialect.name == "postgresql" else JSON())


class GeographyPoint(UserDefinedType):
    """PostGIS geography point; TEXT on SQLite, where spatial queries are disabled."""
    cache_ok = True

    def get_col_spec(self, **_kw):
        return "TEXT"


@compiles(GeographyPoint, "postgresql")
def compile_geography_point(_type, _compiler, **_kw):
    return "geography(POINT, 4326)"


class ItemStatus(str, Enum):
    lost = "lost"
    found = "found"
    resolved = "resolved"


class ClaimStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class MembershipPolicy(str, Enum):
    """How a new account proves it belongs to a college (no email verification yet)."""
    closed = "closed"
    email_domain = "email_domain"
    join_code = "join_code"
    email_domain_or_join_code = "email_domain_or_join_code"
    email_domain_and_join_code = "email_domain_and_join_code"


def now_utc():
    return datetime.now(timezone.utc)


class College(Base):
    __tablename__ = "colleges"
    __table_args__ = (
        CheckConstraint("membership_policy IN ('closed', 'email_domain', 'join_code', "
                        "'email_domain_or_join_code', 'email_domain_and_join_code')",
                        name="ck_colleges_membership_policy"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    membership_policy: Mapped[str] = mapped_column(String(40), default=MembershipPolicy.closed.value)
    allowed_email_domains: Mapped[list[str]] = mapped_column(JSON, default=list)
    join_code_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    center_latitude: Mapped[float] = mapped_column(Float)
    center_longitude: Mapped[float] = mapped_column(Float)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class User(Base):
    __tablename__ = "users"
    # (id, college_id) is a referenceable key so items/claims can require same-college users at the database level.
    __table_args__ = (UniqueConstraint("id", "college_id", name="uq_users_id_college_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    college_id: Mapped[int] = mapped_column(ForeignKey("colleges.id", name="fk_users_college_id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    college = relationship("College", foreign_keys=[college_id], lazy="joined")


class Item(Base):
    __tablename__ = "items"
    __table_args__ = (
        UniqueConstraint("id", "college_id", name="uq_items_id_college_id"),
        ForeignKeyConstraint(["owner_id", "college_id"], ["users.id", "users.college_id"], name="fk_items_owner_same_college"),
        Index("ix_items_college_id_status", "college_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    college_id: Mapped[int] = mapped_column(ForeignKey("colleges.id", name="fk_items_college_id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[ItemStatus] = mapped_column(SqlEnum(ItemStatus), index=True)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(80), index=True)
    location_name: Mapped[str] = mapped_column(String(160), default="")
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    location: Mapped[str | None] = mapped_column(GeographyPoint(), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    image_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    image_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    embedding: Mapped[list[float] | None] = mapped_column(Embedding(), nullable=True)
    image_embedding_provider: Mapped[str | None] = mapped_column(String(160), nullable=True)
    text_embedding: Mapped[list[float] | None] = mapped_column(Embedding(), nullable=True)
    text_embedding_provider: Mapped[str | None] = mapped_column(String(160), nullable=True)
    verification_question: Mapped[str | None] = mapped_column(String(500), nullable=True)
    verification_answer_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    owner = relationship("User", foreign_keys=[owner_id])


Index("ix_items_embedding_hnsw", Item.embedding, postgresql_using="hnsw",
      postgresql_ops={"embedding": "vector_cosine_ops"}).ddl_if(dialect="postgresql")
Index("ix_items_text_embedding_hnsw", Item.text_embedding, postgresql_using="hnsw",
      postgresql_ops={"text_embedding": "vector_cosine_ops"}).ddl_if(dialect="postgresql")


class Claim(Base):
    __tablename__ = "claims"
    __table_args__ = (
        ForeignKeyConstraint(["item_id", "college_id"], ["items.id", "items.college_id"], name="fk_claims_item_same_college"),
        ForeignKeyConstraint(["claimant_id", "college_id"], ["users.id", "users.college_id"], name="fk_claims_claimant_same_college"),
        ForeignKeyConstraint(["reviewed_by_id", "college_id"], ["users.id", "users.college_id"], name="fk_claims_reviewer_same_college"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    college_id: Mapped[int] = mapped_column(ForeignKey("colleges.id", name="fk_claims_college_id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    claimant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[ClaimStatus] = mapped_column(SqlEnum(ClaimStatus), default=ClaimStatus.pending)
    verification_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    item = relationship("Item", foreign_keys=[item_id])
    claimant = relationship("User", foreign_keys=[claimant_id])
    reviewed_by = relationship("User", foreign_keys=[reviewed_by_id])

class MatchFeedback(Base):
    __tablename__ = "match_feedback"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_a_id: Mapped[int] = mapped_column(Integer, index=True)
    item_b_id: Mapped[int] = mapped_column(Integer, index=True)
    score: Mapped[float] = mapped_column(Float)

"""SQLAlchemy models are declared here and imported by Alembic for autogeneration."""

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base

# JSONB on Postgres, plain JSON elsewhere so the test suite can run on SQLite.
JsonList = JSONB().with_variant(JSON(), "sqlite")
# Same, but Python None is stored as SQL NULL so "is it set?" can be asked in a query.
JsonOrNull = JSONB(none_as_null=True).with_variant(JSON(none_as_null=True), "sqlite")


# Conversations with the chat assistant are kept apart from the rest of the data, in their
# own Postgres schema.
CHAT_SCHEMA = "chat"


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    """Authentication record. Role decides whether a Coach or Customer row exists."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _pk()
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    first_name: Mapped[str] = mapped_column(String(60), nullable=False)
    last_name: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="customer")
    # "metric" or "imperial". Only changes how values are shown and entered; storage is metric.
    unit_system: Mapped[str] = mapped_column(
        String(10), nullable=False, default="metric", server_default="metric"
    )

    disclaimer_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    coach: Mapped["Coach | None"] = relationship(back_populates="user", uselist=False)
    customer: Mapped["Customer | None"] = relationship(back_populates="user", uselist=False)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class Coach(Base):
    __tablename__ = "coaches"

    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )

    specialization: Mapped[str | None] = mapped_column(String(120))
    years_experience: Mapped[int | None] = mapped_column(Integer)
    bio: Mapped[str | None] = mapped_column(String(500))
    gender: Mapped[str | None] = mapped_column(String(20))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    profile_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Where the voice agent phones the coach about a customer who needs attention, in
    # international form ("+919876543210"). Shown to nobody but the coach.
    phone_number: Mapped[str | None] = mapped_column(String(16))
    # When the coach agreed to be phoned. Empty: the coach is not phoned.
    calls_agreed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="coach")
    # One coach has many customers.
    customers: Mapped[list["Customer"]] = relationship(back_populates="coach")


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    coach_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("coaches.id", ondelete="SET NULL"), index=True
    )
    # The customer shares this code with a coach to consent to being trained by them.
    share_code: Mapped[str] = mapped_column(String(12), unique=True, index=True, nullable=False)

    # --- Demographic ---
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str | None] = mapped_column(String(20))
    # ISO 3166-1 alpha-2. India uses the Asian BMI cut-offs as its primary standard.
    country: Mapped[str] = mapped_column(
        String(2), nullable=False, default="IN", server_default="IN"
    )

    # --- Physiological ---
    height_cm: Mapped[float | None] = mapped_column(Float)
    weight_kg: Mapped[float | None] = mapped_column(Float)
    waist_cm: Mapped[float | None] = mapped_column(Float)
    neck_cm: Mapped[float | None] = mapped_column(Float)
    hip_cm: Mapped[float | None] = mapped_column(Float)

    # --- Lifestyle & goals ---
    activity_level: Mapped[str | None] = mapped_column(String(30))
    primary_goal: Mapped[str | None] = mapped_column(String(30))
    diet_type: Mapped[str | None] = mapped_column(String(30))
    budget_level: Mapped[str | None] = mapped_column(String(10))
    stress_level: Mapped[str | None] = mapped_column(String(10))

    # --- Workout preferences ---
    training_experience: Mapped[str | None] = mapped_column(String(20))
    training_location: Mapped[str | None] = mapped_column(String(10))
    training_days_per_week: Mapped[int | None] = mapped_column(Integer)

    # --- Variable-length lists, stored as JSONB ---
    dietary_preferences: Mapped[list[str] | None] = mapped_column(JsonList)
    medical_conditions: Mapped[list[str] | None] = mapped_column(JsonList)
    # [{"body_part", "severity", "recovery_status", "date_of_injury", "notes"}]
    injuries: Mapped[list[dict] | None] = mapped_column(JsonList)

    profile_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Set when a completed profile changes, so the coach can tell which plans are out of date.
    profile_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # kcal/day the coach added or removed after weekly reviews (FR-5.7). Reset on goal change.
    calorie_adjustment: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    user: Mapped[User] = relationship(back_populates="customer")
    coach: Mapped[Coach | None] = relationship(back_populates="customers")
    plans: Mapped[list["WorkoutDietPlan"]] = relationship(
        back_populates="customer", cascade="all, delete-orphan"
    )
    requests: Mapped[list["CustomerRequest"]] = relationship(
        back_populates="customer", cascade="all, delete-orphan"
    )
    measurements: Mapped[list["BodyMeasurement"]] = relationship(
        back_populates="customer", cascade="all, delete-orphan"
    )

    @property
    def age(self) -> int | None:
        if self.date_of_birth is None:
            return None
        today = date.today()
        had_birthday = (today.month, today.day) >= (
            self.date_of_birth.month,
            self.date_of_birth.day,
        )
        return today.year - self.date_of_birth.year - (0 if had_birthday else 1)


class WorkoutDietPlan(Base):
    """A workout or diet plan created by a coach for one of their customers."""

    __tablename__ = "workout_diet_plans"

    id: Mapped[uuid.UUID] = _pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # Cleared if the coach deletes their account; the customer keeps the plan.
    coach_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("coaches.id", ondelete="SET NULL"), index=True
    )

    plan_type: Mapped[str] = mapped_column(String(10), nullable=False)  # "workout" | "diet"
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    content: Mapped[dict] = mapped_column(JsonList, nullable=False)
    # Customers must accept a plan before its contents are released to them.
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # "draft": only the coach sees it. "sent": released to the customer. "discarded": hidden.
    status: Mapped[str] = mapped_column(
        String(10), nullable=False, default="sent", server_default="sent", index=True
    )
    generator: Mapped[str] = mapped_column(
        String(10), nullable=False, default="rules", server_default="rules"
    )
    # When a draft was released to the customer. Empty for plans that were sent on creation.
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # For AI drafts: model, prompt version, handbook sources, gateway attempts, trace ID.
    generation_meta: Mapped[dict | None] = mapped_column(JsonOrNull)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    customer: Mapped[Customer] = relationship(back_populates="plans")

    @classmethod
    def newest_first(cls):  # type: ignore[no-untyped-def]
        """Order by when the customer received the plan, so a draft sent later counts as newer."""
        return func.coalesce(cls.sent_at, cls.created_at).desc()


class CustomerRequest(Base):
    """Something a customer asks of their coach: a meal swap, workout change, injury or
    question. A safety concern is raised for the customer by the chat assistant, when they
    ask about a dangerous practice or describe a possible emergency."""

    __tablename__ = "customer_requests"

    id: Mapped[uuid.UUID] = _pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # Cleared if the coach deletes their account; the customer keeps their request history.
    coach_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("coaches.id", ondelete="SET NULL"), index=True
    )
    # Only meal requests point at a plan.
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workout_diet_plans.id", ondelete="CASCADE"), index=True
    )

    # meal | workout | diet | injury | query | safety
    request_type: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending")
    description: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    # Meal requests: [{"day", "session", "items": ["food name", ...]}]
    requested_meals: Mapped[list | None] = mapped_column(JsonList)
    # Same shape, but each item carries quantity, calories and macros set by the coach.
    approved_meals: Mapped[list | None] = mapped_column(JsonList)
    coach_note: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    # Set when the chat assistant raised the request (an injury the customer told it about):
    # what the assistant answered. The request stays pending until the coach responds.
    ai_answer: Mapped[str | None] = mapped_column(Text)
    # The coach gave the answer to the voice agent on a phone call, and it was written down
    # from what they said.
    answered_by_phone: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    customer: Mapped[Customer] = relationship(back_populates="requests")
    plan: Mapped[WorkoutDietPlan | None] = relationship()
    # Read only: calls are added on their own, and go with the request in the database.
    calls: Mapped[list["CoachCall"]] = relationship(order_by="CoachCall.created_at", viewonly=True)


class CoachCall(Base):
    """A phone call the voice agent placed to a coach about a customer's request, or the
    reason it was not placed. What was said is not kept: a reply the coach gave goes on the
    request."""

    __tablename__ = "coach_calls"

    id: Mapped[uuid.UUID] = _pk()
    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customer_requests.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # Goes with the customer as well: the call was about them.
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    coach_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("coaches.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # chat_injury | logged_injury | dangerous_practice | emergency
    reason: Mapped[str] = mapped_column(String(20), nullable=False)
    # not_placed | placed | connected | no_answer | busy | failed
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    # Once a connected call has ended: answered | no_reply | not_the_coach
    outcome: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    # Why the call was not placed, or why it failed, in words for the coach.
    note: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    # Sarvam's name for the call, and the fingerprint of the secret its result must carry.
    attempt_id: Mapped[str | None] = mapped_column(String(80), index=True)
    token_hash: Mapped[str | None] = mapped_column(String(64))
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BodyMeasurement(Base):
    """One logged set of body measurements. Fields the customer didn't measure stay empty."""

    __tablename__ = "body_measurements"

    id: Mapped[uuid.UUID] = _pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    weight_kg: Mapped[float | None] = mapped_column(Float)
    height_cm: Mapped[float | None] = mapped_column(Float)
    waist_cm: Mapped[float | None] = mapped_column(Float)
    neck_cm: Mapped[float | None] = mapped_column(Float)
    hip_cm: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    customer: Mapped[Customer] = relationship(back_populates="measurements")


class MedicalDocument(Base):
    """One entry of a customer's medical history: the analysis of a medical document they
    uploaded. The file itself, and the text read from it, are not kept."""

    __tablename__ = "medical_documents"

    id: Mapped[uuid.UUID] = _pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    file_name: Mapped[str] = mapped_column(String(80), nullable=False)
    file_type: Mapped[str] = mapped_column(String(10), nullable=False)  # pdf | png | jpg
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    pages: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="profile")  # profile | chat
    # What was worked out from the document: its type, a summary, the findings, the conditions
    # it states, medicines and advice as written, and precautions for training and eating.
    analysis: Mapped[dict] = mapped_column(JsonList, nullable=False)
    # Set in Python, so two documents added in the same second keep their order.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)


class ProgressLog(Base):
    """A customer's daily check-in: workout done, meals eaten and how they felt."""

    __tablename__ = "progress_logs"
    __table_args__ = (UniqueConstraint("customer_id", "log_date"),)

    id: Mapped[uuid.UUID] = _pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    log_date: Mapped[date] = mapped_column(Date, nullable=False)
    # {"completed", "plan_day", "exercises": [{"name", "sets", "reps", "weight_kg"}]}
    workout: Mapped[dict | None] = mapped_column(JsonList)
    # [{"session", "status": "followed" | "other" | "skipped", "note"}]
    meals: Mapped[list | None] = mapped_column(JsonList)
    mood: Mapped[int | None] = mapped_column(Integer)
    energy: Mapped[int | None] = mapped_column(Integer)
    soreness: Mapped[int | None] = mapped_column(Integer)
    sleep_hours: Mapped[float | None] = mapped_column(Float)
    notes: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("customer_requests.id", ondelete="CASCADE")
    )
    # The customer a coach's notification is about. Goes with the customer, because health
    # alerts contain their personal data.
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    # general | health | health_urgent
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="general", server_default="general"
    )
    message: Mapped[str] = mapped_column(String(600), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WeeklyReview(Base):
    """A look back over one week of check-ins and weigh-ins (FR-5.6), with an optional
    calorie adjustment for the coach to apply (FR-5.7)."""

    __tablename__ = "weekly_reviews"
    # Backstop for the per-customer lock in services/weekly_review: one review per week.
    __table_args__ = (UniqueConstraint("customer_id", "period_end"),)

    id: Mapped[uuid.UUID] = _pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    # Adherence, wellness averages, weight trend and expected rate; see services/weekly_review.
    stats: Mapped[dict] = mapped_column(JsonList, nullable=False)
    summary: Mapped[str] = mapped_column(String(1000), nullable=False)
    recommended_adjustment: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # open | applied | dismissed | superseded (a newer review replaced it) | none (nothing to do)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="open")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class GuardrailEvent(Base):
    """Audit log of every time a safety rule blocked, changed or warned about advice (FR-7.7)."""

    __tablename__ = "guardrail_events"

    id: Mapped[uuid.UUID] = _pk()
    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True, nullable=False
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workout_diet_plans.id", ondelete="CASCADE")
    )
    source: Mapped[str] = mapped_column(String(20), nullable=False)  # plan | weekly_review
    rule: Mapped[str] = mapped_column(String(40), nullable=False)
    action: Mapped[str] = mapped_column(String(10), nullable=False)  # blocked|adjusted|warned
    detail: Mapped[str] = mapped_column(String(1000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AuthSession(Base):
    """One signed-in browser or device. Revoking it ends both its access and refresh tokens."""

    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # The refresh token currently valid for this session. Rotated on every refresh.
    refresh_jti: Mapped[str] = mapped_column(String(64), nullable=False)
    # The token it replaced, still honoured briefly so parallel tabs refreshing at once don't
    # look like a stolen token being replayed.
    previous_jti: Mapped[str | None] = mapped_column(String(64))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # True when the user ticked "Keep me signed in": the cookies then outlive the browser.
    remember: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


__all__ = [
    "AuthSession",
    "Base",
    "BodyMeasurement",
    "Coach",
    "Customer",
    "CustomerRequest",
    "GuardrailEvent",
    "Notification",
    "ProgressLog",
    "User",
    "WeeklyReview",
    "WorkoutDietPlan",
]


class ChatSession(Base):
    """One conversation with the chat assistant. Customers and coaches both have them."""

    __tablename__ = "sessions"
    __table_args__ = {"schema": CHAT_SCHEMA}

    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(80), nullable=False, default="New chat")
    # The person the conversation is about, chosen with an @mention: a customer's ID when a
    # coach is chatting, the coach's ID when a customer is. Checked again on every message,
    # so an ID that is no longer allowed is simply ignored.
    focus_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True))
    # The language answers are written in, chosen with a #hashtag, as a code such as "hi-IN".
    # Empty means English.
    language: Mapped[str | None] = mapped_column(String(10))
    # Set in Python, not by the database, so messages written in the same second keep their order.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)

    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", passive_deletes=True
    )


class ChatMessage(Base):
    """One turn of a conversation: what the user asked, or what the assistant answered."""

    __tablename__ = "messages"
    __table_args__ = {"schema": CHAT_SCHEMA}

    id: Mapped[uuid.UUID] = _pk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{CHAT_SCHEMA}.sessions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role: Mapped[str] = mapped_column(String(10), nullable=False)  # "user" | "assistant"
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # complete | stopped (the user stopped it partway) | blocked (replaced by a safety check)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="complete")
    # For answers: the model, the tools it used, token counts, the safety check and the trace ID.
    meta: Mapped[dict | None] = mapped_column(JsonOrNull)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)

    session: Mapped[ChatSession] = relationship(back_populates="messages")


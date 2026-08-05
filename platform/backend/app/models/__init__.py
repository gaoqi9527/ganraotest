"""SQLAlchemy database models."""

import uuid
from datetime import datetime, timezone
from sqlalchemy import create_engine, String, Float, Integer, Boolean, Text, DateTime, ForeignKey, inspect, text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from app.config import settings

engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def create_tables():
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
    _migrate_test_results_table()
    _migrate_test_runs_table()


def _migrate_test_results_table() -> None:
    """轻量迁移：为既有 SQLite 库补齐新增字段。"""
    required_columns = {
        "attach_status": "TEXT",
        "retry_count": "INTEGER DEFAULT 0",
        "failure_reason": "TEXT",
        "floor_hit": "BOOLEAN DEFAULT 0",
        "censored_type": "TEXT",
        "channel_label": "TEXT",
    }
    inspector = inspect(engine)
    try:
        existing = {col["name"] for col in inspector.get_columns("test_results")}
    except Exception:
        return

    with engine.begin() as conn:
        for col, ddl in required_columns.items():
            if col not in existing:
                conn.execute(text(f"ALTER TABLE test_results ADD COLUMN {col} {ddl}"))


def _migrate_test_runs_table() -> None:
    """轻量迁移：为既有 SQLite 库补齐 test_runs 审计字段。"""
    required_columns = {
        "resume_count": "INTEGER DEFAULT 0",
        "last_resume_at": "DATETIME",
        "last_resume_include_failed": "BOOLEAN DEFAULT 0",
    }
    inspector = inspect(engine)
    try:
        existing = {col["name"] for col in inspector.get_columns("test_runs")}
    except Exception:
        return

    with engine.begin() as conn:
        for col, ddl in required_columns.items():
            if col not in existing:
                conn.execute(text(f"ALTER TABLE test_runs ADD COLUMN {col} {ddl}"))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime | None) -> str | None:
    """序列化 UTC 时间（SQLite 读出 naive 时按 UTC 处理）。"""
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat(timespec="seconds")


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(128))
    code: Mapped[str] = mapped_column(String(32), unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)


class TestPlan(Base):
    __tablename__ = "test_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    yaml_config: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)

    project: Mapped[Project] = relationship()


class TestRun(Base):
    __tablename__ = "test_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id"), nullable=False)
    test_plan_id: Mapped[str] = mapped_column(String(36), ForeignKey("test_plans.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending, running, completed, failed, cancelled
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    phone_serial: Mapped[str] = mapped_column(String(64))
    phone_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    callbox_name: Mapped[str] = mapped_column(String(64))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resume_count: Mapped[int] = mapped_column(Integer, default=0)
    last_resume_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_resume_include_failed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

    project: Mapped[Project] = relationship()
    test_plan: Mapped[TestPlan] = relationship()
    results: Mapped[list["TestResult"]] = relationship(back_populates="test_run", cascade="all, delete-orphan")
    task_records: Mapped[list["TaskRecord"]] = relationship(back_populates="test_run", cascade="all, delete-orphan")


class TestResult(Base):
    __tablename__ = "test_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    test_run_id: Mapped[str] = mapped_column(String(36), ForeignKey("test_runs.id"), nullable=False)
    technology: Mapped[str] = mapped_column(String(10))   # "LTE", "NR"
    band: Mapped[str] = mapped_column(String(10))         # "B3", "N78"
    channel_label: Mapped[str | None] = mapped_column(String(8), nullable=True)  # L/M/H
    scenario: Mapped[str] = mapped_column(String(64))     # APK TestModule ID，如 "screen_off" / "rear_camera"
    is_reference: Mapped[bool] = mapped_column(Boolean, default=False)
    iteration: Mapped[int] = mapped_column(Integer, default=0)
    sensitivity_dbm: Mapped[float] = mapped_column(Float)
    target_bler: Mapped[float] = mapped_column(Float)
    achieved_bler: Mapped[float | None] = mapped_column(Float, nullable=True)
    reference_sensitivity_dbm: Mapped[float | None] = mapped_column(Float, nullable=True)
    desense_db: Mapped[float | None] = mapped_column(Float, nullable=True)
    measured_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    measurement_duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    sweep_data_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    attach_status: Mapped[str | None] = mapped_column(String(24), nullable=True)  # OK / ATTACH_FAIL
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    floor_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    censored_type: Mapped[str | None] = mapped_column(String(32), nullable=True)  # LOWER_BOUND / N_A

    test_run: Mapped[TestRun] = relationship(back_populates="results")


class TaskRecord(Base):
    __tablename__ = "task_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    test_run_id: Mapped[str] = mapped_column(String(36), ForeignKey("test_runs.id"), nullable=False)
    technology: Mapped[str] = mapped_column(String(10))
    band: Mapped[str] = mapped_column(String(10))
    channel_label: Mapped[str | None] = mapped_column(String(8), nullable=True)
    dl_channel: Mapped[int] = mapped_column(Integer)
    ul_channel: Mapped[int] = mapped_column(Integer)
    scenario: Mapped[str] = mapped_column(String(64))
    is_reference: Mapped[bool] = mapped_column(Boolean, default=False)
    iteration: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending/running/pass/fail/partial/skipped
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    test_run: Mapped[TestRun] = relationship(back_populates="task_records")
    search_logs: Mapped[list["SearchLog"]] = relationship(back_populates="task_record")


class SearchLog(Base):
    """探底原始点（边测边存，每点 COMMIT）。"""

    __tablename__ = "search_log"
    __table_args__ = (UniqueConstraint("task_record_id", "seq", name="uq_search_log_task_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    test_run_id: Mapped[str] = mapped_column(String(36), ForeignKey("test_runs.id"), nullable=False, index=True)
    task_record_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("task_records.id"), nullable=False, index=True
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    power_dbm: Mapped[float] = mapped_column(Float)
    bler: Mapped[float] = mapped_column(Float)
    stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    callstatic: Mapped[int | None] = mapped_column(Integer, nullable=True)
    callstat: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tx_power_dbm: Mapped[float | None] = mapped_column(Float, nullable=True)
    rsrp_report: Mapped[float | None] = mapped_column(Float, nullable=True)
    link_lost: Mapped[bool] = mapped_column(Boolean, default=False)
    link_abort_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    fine_debounced: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    samples_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    extra_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    measured_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

    task_record: Mapped[TaskRecord] = relationship(back_populates="search_logs")


class EventLog(Base):
    """运行事件：recovery / scenario / system / instrument。"""

    __tablename__ = "event_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    test_run_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("test_runs.id"), nullable=True, index=True
    )
    task_record_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("task_records.id"), nullable=True, index=True
    )
    category: Mapped[str] = mapped_column(String(32))
    level: Mapped[str] = mapped_column(String(16), default="info")
    message: Mapped[str] = mapped_column(Text)
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class DeviceInfo(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    serial: Mapped[str] = mapped_column(String(64), unique=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    android_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    at_port: Mapped[str | None] = mapped_column(String(16), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

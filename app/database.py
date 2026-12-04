from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Text, UniqueConstraint, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DB_PATH, PINE_DIR, STORAGE_DIR


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(16), nullable=False, default="user")  # admin | user
    must_change_password = Column(Boolean, nullable=False, default=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class PineScript(Base):
    __tablename__ = "pine_scripts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False)
    filename = Column(String(255), nullable=False)
    file_path = Column(String(512), nullable=False, default="")
    pine_content = Column(Text, nullable=True)
    al_condition = Column(Text, nullable=True)
    al_source = Column(String(64), nullable=True)  # plotshape, variable, alertcondition
    input_defaults = Column(Text, nullable=True)  # JSON: saved Pine input overrides
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class ScheduledScan(Base):
    __tablename__ = "scheduled_scans"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    name = Column(String(255), nullable=False)
    config_json = Column(Text, nullable=False)
    schedule_type = Column(String(32), nullable=False, default="daily")  # hourly, every_4h, daily, weekly
    hour = Column(Integer, nullable=False, default=8)
    minute = Column(Integer, nullable=False, default=30)
    end_hour = Column(Integer, nullable=True)  # hourly/every_4h window end (inclusive)
    weekday = Column(Integer, nullable=True)  # legacy weekly (0=Mon .. 6=Sun)
    weekdays = Column(Text, nullable=True)  # comma-separated 0..6 for daily multi-day
    timezone = Column(String(64), nullable=False, default="Europe/Istanbul")
    email_to = Column(Text, nullable=False, default="")
    telegram_to = Column(Text, nullable=True)
    telegram_bot_token = Column(Text, nullable=True)
    notify_email = Column(Boolean, nullable=False, default=True)
    notify_telegram = Column(Boolean, nullable=False, default=True)
    enabled = Column(Boolean, nullable=False, default=True)
    last_run_at = Column(DateTime, nullable=True)
    last_status = Column(String(32), nullable=True)
    last_match_count = Column(Integer, nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class ScanRun(Base):
    __tablename__ = "scan_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    scheduled_scan_id = Column(Integer, nullable=False, index=True)
    started_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    finished_at = Column(DateTime, nullable=True)
    status = Column(String(32), nullable=False, default="running")
    match_count = Column(Integer, nullable=True)
    results_json = Column(Text, nullable=True)
    tv_list_text = Column(Text, nullable=True)
    email_sent = Column(Boolean, nullable=False, default=False)
    error_message = Column(Text, nullable=True)


class AlarmBarMark(Base):
    """Last closed bar each alarm evaluated per symbol (catch-up after a missed run)."""

    __tablename__ = "alarm_bar_marks"

    scheduled_scan_id = Column(Integer, primary_key=True)
    symbol = Column(String(32), primary_key=True)
    last_bar = Column(String(40), nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class ScanSignalLast(Base):
    """Last emitted signal price per user/scan/symbol/direction (repeat filter)."""

    __tablename__ = "scan_signal_last"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "fingerprint",
            "symbol",
            "direction",
            name="uq_scan_signal_last",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    fingerprint = Column(String(255), nullable=False, index=True)
    symbol = Column(String(32), nullable=False)
    direction = Column(String(8), nullable=False, default="AL")
    price = Column(Float, nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class ViopSignal(Base):
    """One VIOP signal that went out on Telegram, tracked for the Performans VIOP tab.

    Times are naive Europe/Istanbul wall-clock.
    Status: open | tp | sl | reverse | notification | expired.
    ``notification`` is a signal that was not opened (a second same-direction
    signal, or the opposite direction while reverse is off). It is not a trade.
    """

    __tablename__ = "viop_signals"
    __table_args__ = (
        UniqueConstraint(
            "scheduled_scan_id",
            "symbol",
            "direction",
            "bar_key",
            name="uq_viop_signal_bar",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    scheduled_scan_id = Column(Integer, nullable=True, index=True)
    source_label = Column(String(255), nullable=False, default="")
    symbol = Column(String(32), nullable=False, index=True)
    direction = Column(String(8), nullable=False, default="AL")
    timeframe = Column(String(16), nullable=False, default="15m")
    bar_key = Column(String(40), nullable=False, default="")
    signal_at = Column(DateTime, nullable=False)
    success_pct = Column(Float, nullable=True)
    entry_price = Column(Float, nullable=False)
    tp_price = Column(Float, nullable=False)
    sl_price = Column(Float, nullable=False)
    current_price = Column(Float, nullable=True)
    max_change_pct = Column(Float, nullable=False, default=0.0)
    reached_1pct = Column(Boolean, nullable=False, default=False)
    # How the Telegram TP/SL was built: "swing" or "pct". Empty on older rows.
    level_mode = Column(String(8), nullable=False, default="")
    status = Column(String(16), nullable=False, default="open", index=True)
    closed_at = Column(DateTime, nullable=True)
    last_checked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class TrackUserSettings(Base):
    __tablename__ = "track_user_settings"

    user_id = Column(Integer, primary_key=True)
    target_pct = Column(Float, nullable=False, default=8.0)
    stop_pct = Column(Float, nullable=False, default=5.0)
    auto_track_enabled = Column(Boolean, nullable=False, default=True)
    auto_close_on_tp_sl = Column(Boolean, nullable=False, default=True)
    auto_close_weekend_intraday = Column(Boolean, nullable=False, default=False)
    weekend_close_hour = Column(Integer, nullable=False, default=23)
    use_tf_level_benchmarks = Column(Boolean, nullable=False, default=True)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class TrackPosition(Base):
    __tablename__ = "track_positions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    universe = Column(String(32), nullable=False)
    entry_price = Column(Float, nullable=False)
    entry_at = Column(DateTime, nullable=False)
    target_price = Column(Float, nullable=False)
    stop_price = Column(Float, nullable=False)
    target_pct = Column(Float, nullable=False)
    stop_pct = Column(Float, nullable=False)
    current_price = Column(Float, nullable=True)
    last_checked_at = Column(DateTime, nullable=True)
    status = Column(String(32), nullable=False, default="active", index=True)
    source_type = Column(String(32), nullable=False, default="scheduled")
    scheduled_scan_id = Column(Integer, nullable=True, index=True)
    scan_run_id = Column(Integer, nullable=True, index=True)
    source_label = Column(String(255), nullable=False, default="")
    schedule_type = Column(String(32), nullable=True)
    timeframe = Column(String(16), nullable=False, default="1d")
    exit_price = Column(Float, nullable=True)
    exit_at = Column(DateTime, nullable=True)
    exit_reason = Column(String(64), nullable=True)
    benchmark_symbol = Column(String(32), nullable=True)
    benchmark_entry_price = Column(Float, nullable=True)
    benchmark_current_price = Column(Float, nullable=True)
    direction = Column(String(8), nullable=False, default="AL")
    indicator_label = Column(String(255), nullable=True)
    max_price = Column(Float, nullable=True)
    min_price = Column(Float, nullable=True)
    first_tp_at = Column(DateTime, nullable=True)
    first_sl_at = Column(DateTime, nullable=True)
    hours_to_tp = Column(Float, nullable=True)
    hours_to_sl = Column(Float, nullable=True)
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class TrackBenchmarkLog(Base):
    __tablename__ = "track_benchmark_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    universe = Column(String(32), nullable=False, index=True)
    price = Column(Float, nullable=False)
    recorded_at = Column(DateTime, nullable=False)


class TrackPriceLog(Base):
    __tablename__ = "track_price_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    position_id = Column(Integer, nullable=False, index=True)
    price = Column(Float, nullable=False)
    recorded_at = Column(DateTime, nullable=False)


class OptimizePreset(Base):
    """Saved Bias tester grids, optionally bound to a contract."""

    __tablename__ = "optimize_presets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    name = Column(String(120), nullable=False)
    symbol = Column(String(32), nullable=False, default="")
    config_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class OptimizeReviewMeta(Base):
    """Singleton weekly Bias-vs-alarm review settings (id=1)."""

    __tablename__ = "optimize_review_meta"

    id = Column(Integer, primary_key=True)
    weekly_enabled = Column(Boolean, nullable=False, default=False)
    notify_email = Column(Boolean, nullable=False, default=True)
    email_to = Column(Text, nullable=False, default="veliakman@gmail.com; akbastt@gmail.com")
    notify_telegram = Column(Boolean, nullable=False, default=True)
    telegram_to = Column(Text, nullable=True)
    config_json = Column(Text, nullable=False, default="{}")
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class OptimizeReviewRun(Base):
    """One sequential 47-pay tester pass compared to alarm settings."""

    __tablename__ = "optimize_review_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    status = Column(String(32), nullable=False, default="queued")
    started_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    finished_at = Column(DateTime, nullable=True)
    current_symbol = Column(String(32), nullable=True)
    done_count = Column(Integer, nullable=False, default=0)
    total_count = Column(Integer, nullable=False, default=0)
    config_json = Column(Text, nullable=False, default="{}")
    report_json = Column(Text, nullable=False, default="{}")
    error_message = Column(Text, nullable=True)


class OptimizeHistory(Base):
    """Saved top-10% (min 100) results of a single-symbol Market Bias tester run."""

    __tablename__ = "optimize_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    timeframe = Column(String(16), nullable=False, default="15m")
    period = Column(String(16), nullable=False, default="60d")
    tested = Column(Integer, nullable=False, default=0)
    passed = Column(Integer, nullable=False, default=0)
    saved_count = Column(Integer, nullable=False, default=0)
    best_wr = Column(Float, nullable=True)
    best_pf = Column(Float, nullable=True)
    best_profit = Column(Float, nullable=True)
    cancelled = Column(Boolean, nullable=False, default=False)
    payload_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), index=True)


def _migrate_db() -> None:
    """Schema updates for existing SQLite DBs. create_all first for fresh installs."""
    Base.metadata.create_all(engine)

    with engine.connect() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(pine_scripts)"))}
        if cols and "pine_content" not in cols:
            conn.execute(text("ALTER TABLE pine_scripts ADD COLUMN pine_content TEXT"))
        if cols and "input_defaults" not in cols:
            conn.execute(text("ALTER TABLE pine_scripts ADD COLUMN input_defaults TEXT"))

        sched_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(scheduled_scans)"))
        }
        if sched_cols and "weekdays" not in sched_cols:
            conn.execute(text("ALTER TABLE scheduled_scans ADD COLUMN weekdays TEXT"))
        if sched_cols and "telegram_to" not in sched_cols:
            conn.execute(text("ALTER TABLE scheduled_scans ADD COLUMN telegram_to TEXT"))
        if sched_cols and "telegram_bot_token" not in sched_cols:
            conn.execute(text("ALTER TABLE scheduled_scans ADD COLUMN telegram_bot_token TEXT"))
        if sched_cols and "notify_telegram" not in sched_cols:
            conn.execute(
                text(
                    "ALTER TABLE scheduled_scans ADD COLUMN notify_telegram BOOLEAN "
                    "NOT NULL DEFAULT 1"
                )
            )
        if sched_cols and "notify_email" not in sched_cols:
            conn.execute(
                text(
                    "ALTER TABLE scheduled_scans ADD COLUMN notify_email BOOLEAN "
                    "NOT NULL DEFAULT 1"
                )
            )
        if sched_cols and "end_hour" not in sched_cols:
            conn.execute(text("ALTER TABLE scheduled_scans ADD COLUMN end_hour INTEGER"))
            conn.execute(
                text(
                    "UPDATE scheduled_scans SET end_hour = 18 "
                    "WHERE schedule_type IN ('hourly', 'every_4h') AND end_hour IS NULL"
                )
            )
            conn.execute(
                text(
                    "UPDATE scheduled_scans SET hour = 10 "
                    "WHERE schedule_type IN ('hourly', 'every_4h') AND hour = 8"
                )
            )
        # 15m/5m/… pencerelerde bitiş boşsa seans sonuna tamamla (sonraki run yarına kaymasın).
        conn.execute(
            text(
                "UPDATE scheduled_scans SET end_hour = 18 WHERE end_hour IS NULL "
                "AND lower(schedule_type) IN ("
                "'3m','5m','15m','30m','1h','2h','4h','8h','12h',"
                "'every_3m','every_5m','every_15m','every_30m','hourly','every_2h','every_4h','every_8h','every_12h'"
                ")"
            )
        )

        pos_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(track_positions)"))}
        if pos_cols:
            if "benchmark_symbol" not in pos_cols:
                conn.execute(text("ALTER TABLE track_positions ADD COLUMN benchmark_symbol TEXT"))
            if "benchmark_entry_price" not in pos_cols:
                conn.execute(text("ALTER TABLE track_positions ADD COLUMN benchmark_entry_price REAL"))
            if "benchmark_current_price" not in pos_cols:
                conn.execute(text("ALTER TABLE track_positions ADD COLUMN benchmark_current_price REAL"))
            extras = {
                "direction": "ALTER TABLE track_positions ADD COLUMN direction VARCHAR(8) DEFAULT 'AL'",
                "indicator_label": "ALTER TABLE track_positions ADD COLUMN indicator_label TEXT",
                "max_price": "ALTER TABLE track_positions ADD COLUMN max_price REAL",
                "min_price": "ALTER TABLE track_positions ADD COLUMN min_price REAL",
                "first_tp_at": "ALTER TABLE track_positions ADD COLUMN first_tp_at DATETIME",
                "first_sl_at": "ALTER TABLE track_positions ADD COLUMN first_sl_at DATETIME",
                "hours_to_tp": "ALTER TABLE track_positions ADD COLUMN hours_to_tp REAL",
                "hours_to_sl": "ALTER TABLE track_positions ADD COLUMN hours_to_sl REAL",
                "archived_at": "ALTER TABLE track_positions ADD COLUMN archived_at DATETIME",
            }
            for name, sql in extras.items():
                if name not in pos_cols:
                    conn.execute(text(sql))
        settings_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(track_user_settings)"))
        }
        if settings_cols and "use_tf_level_benchmarks" not in settings_cols:
            conn.execute(
                text(
                    "ALTER TABLE track_user_settings ADD COLUMN "
                    "use_tf_level_benchmarks BOOLEAN NOT NULL DEFAULT 1"
                )
            )
        review_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(optimize_review_meta)"))
        }
        if review_cols and "notify_email" not in review_cols:
            conn.execute(
                text(
                    "ALTER TABLE optimize_review_meta ADD COLUMN "
                    "notify_email BOOLEAN NOT NULL DEFAULT 1"
                )
            )
        if review_cols and "email_to" not in review_cols:
            conn.execute(
                text(
                    "ALTER TABLE optimize_review_meta ADD COLUMN email_to TEXT "
                    "NOT NULL DEFAULT 'veliakman@gmail.com; akbastt@gmail.com'"
                )
            )
        if review_cols and "notify_telegram" not in review_cols:
            conn.execute(
                text(
                    "ALTER TABLE optimize_review_meta ADD COLUMN "
                    "notify_telegram BOOLEAN NOT NULL DEFAULT 1"
                )
            )
        if review_cols and "telegram_to" not in review_cols:
            conn.execute(text("ALTER TABLE optimize_review_meta ADD COLUMN telegram_to TEXT"))

        viop_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(viop_signals)"))}
        if viop_cols and "level_mode" not in viop_cols:
            conn.execute(
                text("ALTER TABLE viop_signals ADD COLUMN level_mode VARCHAR(8) NOT NULL DEFAULT ''")
            )
        conn.commit()


STORAGE_DIR.mkdir(parents=True, exist_ok=True)
PINE_DIR.mkdir(parents=True, exist_ok=True)

# SQLite connections are cheap. Each request holds one for its whole life, and
# scans/tester jobs run next to the pollers, so the stock 5+10 pool ran dry.
engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 30},
    pool_size=20,
    max_overflow=40,
    pool_timeout=60,
)


@event.listens_for(engine, "connect")
def _sqlite_on_connect(dbapi_conn, _connection_record) -> None:
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
_migrate_db()


def bootstrap_auth() -> None:
    from app.config import (
        ADMIN_MUST_CHANGE_ON_NEXT_LOGIN,
        ADMIN_PASSWORD,
        ADMIN_USERNAME,
    )
    from app.services.auth_service import bootstrap_admin

    db = SessionLocal()
    try:
        bootstrap_admin(db, ADMIN_USERNAME, ADMIN_PASSWORD)
        if ADMIN_MUST_CHANGE_ON_NEXT_LOGIN:
            admin = (
                db.query(User)
                .filter(User.username == ADMIN_USERNAME, User.role == "admin")
                .first()
            )
            if admin:
                admin.must_change_password = True
                db.commit()
    finally:
        db.close()


bootstrap_auth()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

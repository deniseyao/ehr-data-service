import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import DBAPIError

# Load the .env file from the project root (one level above /pipeline)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# Each part of the project connects with its own database user
ROLES = ("admin", "pipeline", "api", "anonymizer", "analyst")

# Phase 2 users work in the research database; they reach the clinical
# database only through fully qualified names (ehr.patient), if granted
RESEARCH_ROLES = ("anonymizer", "analyst")


def get_engine(role):
    """Create a SQLAlchemy engine for one database user.

    role: "admin" (schema setup), "pipeline" (data loading), "api" (REST API),
    "anonymizer" (builds the research extract) or "analyst" (reads it).
    The matching credentials are read from .env (e.g. PIPELINE_DB_USER).
    """
    if role not in ROLES:
        raise ValueError(f"Unknown role '{role}'. Expected one of: {', '.join(ROLES)}")

    prefix = role.upper()
    user = os.getenv(f"{prefix}_DB_USER")
    password = os.getenv(f"{prefix}_DB_PASSWORD")
    if not user or not password:
        raise RuntimeError(f"Missing {prefix}_DB_USER or {prefix}_DB_PASSWORD in .env")

    url = URL.create(
        drivername="mysql+pymysql",
        username=user,
        password=password,
        host=os.getenv("DB_HOST"),
        port=int(os.getenv("DB_PORT")),
        database=os.getenv("RESEARCH_DB_NAME" if role in RESEARCH_ROLES else "DB_NAME"),
        query={"charset": "utf8mb4"},
    )
    return create_engine(url)


if __name__ == "__main__":
    # 1. Each user can connect
    for role in ROLES:
        with get_engine(role).connect() as conn:
            current = conn.execute(text("SELECT CURRENT_USER()")).scalar()
            print(f"{role}: connected as {current}")

    # 2. Forbidden operations are refused by the database.
    #    "WHERE 1 = 0" matches no rows, so nothing could change even if allowed.
    checks = [
        ("api", "UPDATE patient SET city = city WHERE 1 = 0"),
        ("api", "DELETE FROM comment WHERE 1 = 0"),
        ("api", "UPDATE ingestion_run SET status = status WHERE 1 = 0"),
        ("api", "DELETE FROM data_quality_issue WHERE 1 = 0"),
        ("pipeline", "UPDATE observation SET status = status WHERE 1 = 0"),
        ("pipeline", "DELETE FROM observation WHERE 1 = 0"),
        ("pipeline", "SELECT COUNT(*) FROM comment"),
        # Phase 2: the anonymizer cannot read what it must never see
        ("anonymizer", "SELECT family_name FROM ehr.patient LIMIT 1"),
        ("anonymizer", "SELECT value_string FROM ehr.observation LIMIT 1"),
        ("anonymizer", "SELECT COUNT(*) FROM ehr.comment"),
        ("anonymizer", "DELETE FROM extract_run WHERE 1 = 0"),
        # Phase 2: the analyst reads the research database only
        ("analyst", "SELECT COUNT(*) FROM ehr.patient"),
        ("analyst", "DELETE FROM research_patient WHERE 1 = 0"),
        ("analyst", "INSERT INTO extract_missingness SELECT * FROM extract_missingness WHERE 1 = 0"),
    ]
    print()
    for role, sql in checks:
        with get_engine(role).connect() as conn:
            try:
                conn.execute(text(sql))
                print(f"{role}: ALLOWED (unexpected!)  {sql}")
            except DBAPIError:
                print(f"{role}: refused, as expected  {sql}")
"""Database connection for the API, as ehr_api (least privilege)."""
from pipeline.db import get_engine

engine = get_engine("api")
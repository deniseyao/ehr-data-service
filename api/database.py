"""Database connections for the API, each with least privilege.

engine: ehr_api, the clinical database (SELECT, plus INSERT on patient and
comment only). research_engine: ehr_analyst, the anonymized extract only
(SELECT on ehr_research), used by the /research/ endpoints alone.
"""
from pipeline.db import get_engine

engine = get_engine("api")
research_engine = get_engine("analyst")

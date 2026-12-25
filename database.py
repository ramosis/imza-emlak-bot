from __future__ import annotations

from config import DB_PATH, settings
from db_parts.fsbo_publish import FsboPublishMixin
from db_parts.properties import PropertiesMixin
from db_parts.requests_agents import RequestsAgentsMixin
from db_parts.review_ingest import ReviewIngestMixin
from db_parts.schema import SchemaMixin
from services.normalizer import BUDGET_FLEXIBILITY


class Database(
    SchemaMixin,
    PropertiesMixin,
    RequestsAgentsMixin,
    FsboPublishMixin,
    ReviewIngestMixin,
):
    """İmza GYO SQLite veritabanı katmanı (modüler mixin bileşimi)."""


db = Database()

import os


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_DIR = os.path.join(ROOT, "db")
BATTLES_DB = os.path.join(DB_DIR, "battles.db")
META_DB = os.path.join(DB_DIR, "meta.db")
META_ARCHIVE = os.path.join(ROOT, "meta-archive")
META_SERVING = os.path.join(ROOT, "meta-serving")


def existing_meta_db():
    """Keep using a pre-reorganization local snapshot until a new one is installed."""
    legacy = os.path.join(ROOT, "meta.db")
    return legacy if not os.path.exists(META_DB) and os.path.isfile(legacy) else META_DB

"""Cedar schema and policies: one permit for approved principals and one forbid per reason code.

Each forbid carries an @id annotation that is returned to clients as the reason code. The files are read once at
start-up and validated against the schema before the gateway accepts any order.
"""

from pathlib import Path

CEDAR_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = CEDAR_DIR / "schema.cedarschema"
POLICIES_PATH = CEDAR_DIR / "policies.cedar"


def load_schema_text() -> str:
    return SCHEMA_PATH.read_text(encoding="utf-8")


def load_policies_text() -> str:
    return POLICIES_PATH.read_text(encoding="utf-8")

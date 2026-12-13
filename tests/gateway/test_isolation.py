"""Rule 3: no model, no network LLM client and nothing from kavach.watch in the order path.

An allowlist rather than a blocklist: a fresh interpreter imports the gateway, and every top-level package it pulls in
must be either the standard library or one of the packages approved below. Adding an import to the order path
therefore means adding it here, in a reviewed change.
"""

import json
import subprocess
import sys

APPROVED = {
    "kavach",
    "fastapi",
    "starlette",
    "anyio",
    "sniffio",
    "pydantic",
    "pydantic_core",
    "pydantic_settings",
    "dotenv",
    "annotated_types",
    "annotated_doc",
    "typing_extensions",
    "typing_inspection",
    "python_multipart",
    "opentelemetry",  # tracing API that FastAPI imports; no network calls on its own
    "cedarpy",
    "duckdb",
    "_duckdb",
    "pyotp",
    "httpx",
    "httpcore",
    "h11",
    "idna",
    "certifi",
    "websockets",
}
FORBIDDEN_KAVACH = ("kavach.watch", "kavach.agent", "kavach.alerts", "kavach.herd", "kavach.marketplace", "kavach.sims")

PROBE = """
import json, sys
before = set(sys.modules)
import kavach.gateway.app, kavach.gateway.service, kavach.gateway.decision
print(json.dumps(sorted(set(sys.modules) - before)))
"""


def test_order_path_imports_only_approved_packages():
    # Trusted input: our own interpreter running the constant PROBE script above.
    probe = [sys.executable, "-c", PROBE]
    output = subprocess.run(probe, capture_output=True, text=True, check=True).stdout  # noqa: S603
    modules = json.loads(output)
    top_level = {name.split(".")[0] for name in modules}
    # Linux builds generate a per-platform standard-library module that stdlib_module_names does not list.
    stdlib = set(sys.stdlib_module_names) | {name for name in top_level if name.startswith("_sysconfigdata")}
    unapproved = top_level - stdlib - APPROVED
    assert not unapproved, f"order path imports unapproved packages: {sorted(unapproved)}"
    leaked = [name for name in modules if name.startswith(FORBIDDEN_KAVACH)]
    assert not leaked, f"order path imports {leaked}"
    for heavy in ("torch", "toto2", "transformers", "openai"):
        assert heavy not in top_level

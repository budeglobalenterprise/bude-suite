"""Skip the tests that read the Flutter apps when their source isn't here.

The app source lives in a private repository, so a clone of this one has no
`mobile-app` folder and those tests can only fail.
"""

from pathlib import Path

_HAS_APPS = any((p / "mobile-app").is_dir() for p in Path(__file__).resolve().parents)

collect_ignore = [] if _HAS_APPS else [
    "bude_api/tests/test_flutter_endpoint_refs.py",
    "bude_api/tests/test_flutter_imports.py",
    "bude_api/tests/test_flutter_l10n_parity.py",
    "bude_api/tests/test_no_orphan_endpoints.py",
]

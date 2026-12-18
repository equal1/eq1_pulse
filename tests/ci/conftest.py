"""Make the standard-library scripts in ``ci/`` importable the way they import each other: as top-level modules.

pytest loads this file before it imports the test modules next to it, whatever the import mode
(``--import-mode=importlib`` here), so they can ``import run`` and ``from python_versions import ...``.
"""

import sys
from pathlib import Path

CI_DIR = Path(__file__).resolve().parents[2] / "ci"

if str(CI_DIR) not in sys.path:
    sys.path.insert(0, str(CI_DIR))

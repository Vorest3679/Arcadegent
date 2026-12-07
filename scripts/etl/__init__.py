"""ETL scripts package.

The ETL helpers reuse the backend's pure geo predicates/coordinate transforms
instead of maintaining a second region model. ``pytest`` adds ``backend`` to
``sys.path``; standalone runs of ``python -m scripts.etl...`` do not, so mirror
the existing one-off migration script and add it once here.
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

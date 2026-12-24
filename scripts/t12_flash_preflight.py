"""Read only the saved A02 Flash metadata. Never send a test request."""

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poc.model_gateway.flash_preflight import main

if __name__ == "__main__":
    raise SystemExit(main())

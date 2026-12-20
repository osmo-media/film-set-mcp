import os
import sys
import tempfile
from pathlib import Path

# Keep what the driver learns from the stand-in camera out of the real cache.
os.environ["FILM_SET_CACHE"] = tempfile.mkdtemp(prefix="film-set-test-")
sys.path.insert(0, str(Path(__file__).parent))

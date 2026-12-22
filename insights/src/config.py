"""Configuration for insights module."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from shared.config import BaseFirebaseConfig, load_env_file

PROJECT_ROOT = load_env_file(__file__)


class Config(BaseFirebaseConfig):
    """Application configuration. Firebase credentials are loaded lazily.

    The FIREBASE_* credential fields and the logic that loads them are inherited
    from shared.config.BaseFirebaseConfig, so they live in exactly one place
    across all phases.
    """

    PROJECT_ROOT: Path = PROJECT_ROOT
    OUTPUTS_DIR: Path = Path(__file__).parent.parent / "outputs"

    def initialize(self) -> None:
        """Load Firebase credentials from environment. Call before using Firebase."""
        self.load_firebase_config()


config = Config()

config.OUTPUTS_DIR.mkdir(exist_ok=True)

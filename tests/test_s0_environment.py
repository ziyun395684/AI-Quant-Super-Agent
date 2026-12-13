"""Environment check for the minimum supported Python runtime and project files."""
from pathlib import Path
import sys
import unittest

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class EnvironmentTest(unittest.TestCase):
    def test_python_runtime_meets_declared_floor(self) -> None:
        self.assertGreaterEqual(sys.version_info[:2], (3, 11))

    def test_project_configuration_exists(self) -> None:
        self.assertTrue((PROJECT_ROOT / "pyproject.toml").is_file())


if __name__ == "__main__":
    unittest.main()


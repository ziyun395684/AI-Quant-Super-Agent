"""Minimal standard-library test proving the S0 scaffold is executable."""
import unittest


class SmokeTest(unittest.TestCase):
    def test_python_arithmetic_smoke(self) -> None:
        self.assertEqual(2 + 2, 4)


if __name__ == "__main__":
    unittest.main()

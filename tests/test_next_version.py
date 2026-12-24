"""The number that .github/next_version.py gives to the next release."""
import importlib.util
import unittest
from pathlib import Path

FILE = Path(__file__).parent.parent / ".github/next_version.py"
spec = importlib.util.spec_from_file_location("next_version", FILE)
next_version = importlib.util.module_from_spec(spec)
spec.loader.exec_module(next_version)


class NextVersion(unittest.TestCase):
    def test_goes_on_with_the_series_of_the_project_file(self):
        tags = ["v0.2.0-beta.12", "v0.3.0-beta.9", "v0.3.0-beta.10", "v0.3.1", "v0.3.0-beta.x", "nightly"]
        for version, expected in {"0.3.0b7": ("0.3.0b11", "v0.3.0-beta.11"), "0.3.0b12": ("0.3.0b12", "v0.3.0-beta.12"),
                                  "0.4.0b1": ("0.4.0b1", "v0.4.0-beta.1"), "0.3.0": ("0.3.2", "v0.3.2"), "1.0.0": ("1.0.0", "v1.0.0")}.items():
            self.assertEqual(next_version.following(version, tags), expected)

    def test_a_version_on_pypi_without_a_tag_is_taken(self):
        self.assertEqual(next_version.following("0.3.0b7", ["v0.3.0-beta.7", "0.3.0b7", "0.3.0b8", "0.2.0"])[0], "0.3.0b9")
        self.assertEqual(next_version.following("0.3.0", ["v0.3.0", "0.3.1"])[0], "0.3.2")

    def test_refuses_what_it_does_not_know(self):
        with self.assertRaises(SystemExit):
            next_version.following("0.3.0rc1", [])

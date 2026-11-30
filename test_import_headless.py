import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


class TestHeadlessImport(unittest.TestCase):
    def test_import_without_display(self):
        os.environ.pop("DISPLAY", None)
        os.environ.pop("WAYLAND_DISPLAY", None)
        import transleter

        self.assertTrue(hasattr(transleter, "TextBlock"))

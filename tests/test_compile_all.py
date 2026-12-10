"""Every application module compiles (some are only imported by commands no test runs)."""
import _src_path  # noqa: F401  (src on sys.path)
import py_compile
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / 'src' / 'oot_rando'


class CompileAll(unittest.TestCase):
    def test_every_module_compiles(self):
        modules = sorted(SRC.rglob('*.py'))
        self.assertTrue(modules)
        # Other parallel tests may import these modules at the same time.
        # Avoid replacing their shared __pycache__ entries, especially on Windows.
        with tempfile.TemporaryDirectory() as output:
            for index, module in enumerate(modules):
                with self.subTest(module=module.relative_to(SRC).as_posix()):
                    py_compile.compile(str(module), doraise=True,
                                       cfile=str(Path(output) / f'{index}.pyc'))


if __name__ == '__main__':
    unittest.main()

"""Check an on-demand Archipelago archive without needing a local game dump."""
import _src_path  # noqa: F401
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from oot_rando.archipelago import apworld_build
from oot_rando.paths import resource

CATALOG = {'locations': [], 'items': []}


class ApworldBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.path = apworld_build.write_apworld(CATALOG, folder / 'oot_remake.apworld')
        cls.archive = cls.enterClassContext(zipfile.ZipFile(cls.path))

    def expected_sources(self):
        package = apworld_build.PACKAGE
        expected = {f'{package}/vendor/{name}': source for name, source in apworld_build.vendored_files()}
        expected[f'{package}/__init__.py'] = resource(apworld_build.TEMPLATE)
        expected[f'{package}/Options.py'] = resource(apworld_build.OPTIONS)
        expected.update({f'{package}/docs/{name}': source for name, source in apworld_build.doc_files()})
        return expected

    def test_members(self):
        package = apworld_build.PACKAGE
        expected = set(self.expected_sources()) | {f'{package}/archipelago.json', f'{package}/catalog.json'}
        self.assertCountEqual(self.archive.namelist(), expected)

    def test_sources_match(self):
        for name, source in self.expected_sources().items():
            with self.subTest(name=name):
                self.assertEqual(self.archive.read(name), source.read_bytes())

    def test_manifest_matches(self):
        stored = json.loads(self.archive.read(f'{apworld_build.PACKAGE}/archipelago.json'))
        self.assertEqual(stored, apworld_build.manifest())
        # Release 0.6.8 uses container version 7; 8 falls back to legacy loading.
        self.assertEqual((stored['version'], stored['compatible_version']), (7, 7))

    def test_catalog_matches_input(self):
        stored = json.loads(self.archive.read(f'{apworld_build.PACKAGE}/catalog.json'))
        self.assertEqual(stored, CATALOG)

    def test_vendored_modules_import_without_the_native_packages(self):
        # Import from the archive itself, with no application or native packages on the path.
        names = [name[:-3].replace('/', '.') for name in apworld_build.VENDORED
                 if name.endswith('.py') and not name.endswith('__init__.py')]
        vendor = f'{self.path.as_posix()}/{apworld_build.PACKAGE}/vendor'
        script = '\n'.join([
            'import importlib, sys',
            'for blocked in ("zstandard", "evfl", "ainb"): sys.modules[blocked] = None',
            f'sys.path.insert(0, {vendor!r})',
            f'for name in {names!r}: importlib.import_module("oot_rando." + name)',
        ])
        result = subprocess.run([sys.executable, '-I', '-c', script], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])


if __name__ == '__main__':
    unittest.main()

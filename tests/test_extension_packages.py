"""Runs the tests of every 拓展功能 package (extensions/<id>/tests) as part of the program's suite."""
import pathlib,sys,unittest
HERE=pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path: sys.path.insert(0,str(HERE))
import ext_helpers  # noqa: E402  (puts the package sources on sys.path)


def load_tests(loader,tests,pattern):
    suite=unittest.TestSuite()
    for folder in sorted(ext_helpers.SOURCE.glob('*/tests')):
        if str(folder) not in sys.path: sys.path.insert(0,str(folder))
        suite.addTests(loader.discover(str(folder),pattern='test*.py',top_level_dir=str(folder)))
    return suite

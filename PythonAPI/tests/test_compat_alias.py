"""The old package names keep working (no server needed): `import valdrada` and `import boundless` alias `spatialtwin`.

    python -m unittest discover -s PythonAPI/tests -p 'test_compat_alias.py' -v
"""
import os
import pickle
import subprocess
import sys
import unittest
import warnings

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import spatialtwin  # noqa: E402


def run_isolated(code):
    """Run `code` in a fresh interpreter with every warning shown; return its stderr (the import warnings) and stdout."""
    env = dict(os.environ, PYTHONPATH=ROOT)
    p = subprocess.run([sys.executable, "-W", "always", "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return p.stdout, p.stderr


class CompatAlias(unittest.TestCase):
    def test_version_and_names(self):
        self.assertEqual(spatialtwin.__version__, "0.3.0")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import valdrada
            import boundless
        self.assertEqual(valdrada.__version__, spatialtwin.__version__)
        self.assertEqual(boundless.__version__, spatialtwin.__version__)

    def test_exactly_one_deprecation_warning(self):
        _, err = run_isolated("import valdrada, valdrada.world, valdrada.util\nfrom valdrada import Client\nimport valdrada")
        self.assertEqual(err.count("DeprecationWarning"), 1, err)
        self.assertIn("spatialtwin", err)
        _, err = run_isolated("import spatialtwin, spatialtwin.world")
        self.assertNotIn("Warning", err)

    def test_in_process_warning_category(self):
        out, _ = run_isolated("import warnings\nwith warnings.catch_warnings(record=True) as w:\n    warnings.simplefilter('always')\n"
                              "    import valdrada\nprint(len(w), w[0].category.__name__, 'spatialtwin' in str(w[0].message))")
        self.assertEqual(out.split(), ["1", "DeprecationWarning", "True"])

    def test_objects_are_the_same(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import valdrada
            import boundless
        for name in spatialtwin.__all__:
            self.assertIs(getattr(valdrada, name), getattr(spatialtwin, name), name)
        self.assertIs(valdrada.Client, spatialtwin.Client)
        self.assertIs(boundless.Client, spatialtwin.Client)
        self.assertIs(valdrada.util, spatialtwin.util)
        self.assertIs(valdrada.Location, spatialtwin.Location)

    def test_submodules(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import valdrada.world
            import boundless.world
            from valdrada.world import World, _wildcard_match
            from valdrada.client import RendererInfo
            from valdrada.transport import KIND_JSON
            from valdrada.png import write_png
            from boundless.sensor_data import ObjectLabel
        import spatialtwin.world
        self.assertIs(valdrada.world, spatialtwin.world)
        self.assertIs(boundless.world, spatialtwin.world)
        self.assertIs(World, spatialtwin.world.World)
        self.assertIs(RendererInfo, spatialtwin.RendererInfo)
        self.assertIs(ObjectLabel, spatialtwin.ObjectLabel)
        self.assertIs(sys.modules["valdrada.transport"], sys.modules["spatialtwin.transport"])
        self.assertIs(write_png, spatialtwin.png.write_png)
        self.assertIs(_wildcard_match, spatialtwin.world._wildcard_match)
        self.assertEqual(KIND_JSON, spatialtwin.transport.KIND_JSON)

    def test_stub_files_exist_for_ides_and_the_alias_is_still_the_real_module(self):
        names = ("actors", "client", "geometry", "png", "sensor_data", "transport", "util", "world")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import valdrada
            import boundless
        for pkg in (valdrada, boundless):
            for name in names:
                path = os.path.join(ROOT, pkg.__name__, name + ".py")
                self.assertTrue(os.path.isfile(path), path)
                # what an IDE reads: a star re-export of the spatialtwin module, nothing else
                with open(path, encoding="utf-8") as f:
                    source = f.read()
                self.assertIn(f"from spatialtwin.{name} import *", source)
                ns = {}
                exec(compile(source, path, "exec"), ns)
                real = getattr(spatialtwin, name)
                exported = [n for n in getattr(real, "__all__", None) or dir(real) if not n.startswith("_")]
                self.assertTrue(exported)
                for n in exported:
                    self.assertIs(ns[n], getattr(real, n), f"{pkg.__name__}/{name}.py {n}")
                # at run time the alias is the real module, never the stub file
                self.assertIs(getattr(pkg, name), real)
                self.assertIs(sys.modules[f"{pkg.__name__}.{name}"], real)
        out, _ = run_isolated("import valdrada.world, spatialtwin.world\nprint(valdrada.world is spatialtwin.world, "
                              "valdrada.world.__file__.endswith('spatialtwin/world.py'))")
        self.assertEqual(out.split(), ["True", "True"])

    def test_error_aliases(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import valdrada
            import boundless
        self.assertIs(valdrada.ValdradaError, spatialtwin.SpatialTwinError)
        self.assertIs(valdrada.BoundlessError, spatialtwin.SpatialTwinError)
        self.assertIs(boundless.BoundlessError, spatialtwin.SpatialTwinError)
        self.assertIs(boundless.ValdradaError, spatialtwin.SpatialTwinError)
        self.assertIs(valdrada.SpatialTwinError, spatialtwin.SpatialTwinError)
        self.assertTrue(issubclass(spatialtwin.ConnectionClosed, valdrada.ValdradaError))

    def test_isinstance_and_except_across_names(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import valdrada
            import boundless
        err = spatialtwin.SpatialTwinError("bad_request", "nope")
        for mod in (valdrada, boundless):
            self.assertIsInstance(err, mod.ValdradaError)
            self.assertIsInstance(err, mod.BoundlessError)
        self.assertIsInstance(valdrada.ValdradaError("x", "y"), spatialtwin.SpatialTwinError)
        self.assertIsInstance(spatialtwin.ConnectionClosed(), valdrada.ValdradaError)
        self.assertIsInstance(spatialtwin.Location(1, 2, 3), valdrada.Location)
        caught = []
        for exc, mod in ((spatialtwin.SpatialTwinError("a", "b"), valdrada), (spatialtwin.ConnectionClosed(), valdrada),
                         (spatialtwin.SpatialTwinError("c", "d"), boundless)):
            try:
                raise exc
            except mod.ValdradaError as e:
                caught.append(e.code)
        self.assertEqual(caught, ["a", "connection_closed", "c"])

    def test_pickle(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import valdrada
        loc = pickle.loads(pickle.dumps(valdrada.Location(1.0, 2.0, 3.0)))
        self.assertIsInstance(loc, spatialtwin.Location)
        self.assertEqual((loc.x, loc.y, loc.z), (1.0, 2.0, 3.0))
        self.assertIs(pickle.loads(pickle.dumps(valdrada.ValdradaError)), spatialtwin.SpatialTwinError)
        self.assertIs(pickle.loads(pickle.dumps(valdrada.Client)), spatialtwin.Client)
        for err in (spatialtwin.SpatialTwinError("bad_request", "nope"), spatialtwin.ConnectionClosed("gone"),
                    spatialtwin.SpatialTwinError("needs_renderer", "no renderer is attached")):
            back = pickle.loads(pickle.dumps(err))
            self.assertIs(type(back), type(err))
            self.assertEqual((back.code, back.message, str(back)), (err.code, err.message, str(err)))
            with self.assertRaises(valdrada.ValdradaError):
                raise back

    def test_legacy_idiom_runs_in_a_fresh_interpreter(self):
        out, _ = run_isolated("import valdrada\nprint(valdrada.Client is __import__('spatialtwin').Client, valdrada.Location(1,2,3))")
        self.assertTrue(out.startswith("True"), out)


if __name__ == "__main__":
    unittest.main()

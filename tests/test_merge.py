"""Merge: the step that turns a model's file or snippet into the target file.

A bug here changes every full_merge and symbol number, so each merge rule
in CLAUDE.md has a test. The Go tests run tools/gomerge (built on first
use) and need the go toolchain.
"""

import shutil
import textwrap
import unittest

from harness import apply_edit, merge_into

GO_TASK = {"lang": "go", "target": "order_handlers.go"}
PY_TASK = {"lang": "python", "target": "order_handlers.py"}
NEW_GO_TASK = {"lang": "go", "target": "health_handlers.go"}  # not in the fixture


def go(src):
    return textwrap.dedent(src).lstrip()


GO_BASE = go("""
    package shop

    import "net/http"

    func (s *Server) orderRoutes(mux *http.ServeMux) {
    	mux.HandleFunc("GET /orders", s.handleListOrders)
    	mux.HandleFunc("POST /orders", s.handleCreateOrder)
    }

    func (s *Server) handleListOrders(w http.ResponseWriter, r *http.Request) {
    	writeJSON(w, http.StatusOK, nil)
    }

    func (s *Server) handleCreateOrder(w http.ResponseWriter, r *http.Request) {
    	writeJSON(w, http.StatusCreated, nil)
    }
""")


@unittest.skipUnless(shutil.which("go"), "needs the go toolchain")
class TestGoMerge(unittest.TestCase):
    def merge(self, snippet, merge="additive"):
        out, err = merge_into(GO_TASK, GO_BASE, go(snippet), merge)
        self.assertIsNone(err)
        return out

    def test_same_name_replaces_and_others_are_kept(self):
        out = self.merge("""
            package shop

            func (s *Server) handleListOrders(w http.ResponseWriter, r *http.Request) {
            	writeJSON(w, http.StatusTeapot, nil)
            }
        """)
        self.assertIn("http.StatusTeapot", out)
        self.assertNotIn("writeJSON(w, http.StatusOK, nil)", out)
        self.assertIn("func (s *Server) handleCreateOrder", out)
        self.assertEqual(out.count("func (s *Server) handleListOrders"), 1)

    def test_new_name_appends(self):
        out = self.merge("""
            package shop

            func (s *Server) handleGetOrder(w http.ResponseWriter, r *http.Request) {}
        """)
        self.assertLess(out.index("handleCreateOrder(w"), out.index("handleGetOrder(w"))

    def test_imports_are_unioned(self):
        out = self.merge("""
            package shop

            import "strings"

            func trimmed(s string) string { return strings.TrimSpace(s) }
        """)
        self.assertIn('"net/http"', out)
        self.assertIn('"strings"', out)

    def test_additive_keeps_existing_routes(self):
        # The model's usual failure: it rewrites the routes function with only
        # the new route. Additive merge keeps the old ones.
        out = self.merge("""
            package shop

            func (s *Server) orderRoutes(mux *http.ServeMux) {
            	mux.HandleFunc("GET /orders/{id}", s.handleGetOrder)
            }
        """)
        for route in ['"GET /orders"', '"POST /orders"', '"GET /orders/{id}"']:
            with self.subTest(route=route):
                self.assertEqual(out.count(route), 1)

    def test_additive_replaces_a_reregistered_route(self):
        out = self.merge("""
            package shop

            func (s *Server) orderRoutes(mux *http.ServeMux) {
            	mux.HandleFunc("GET /orders", s.handleListOrdersV2)
            }
        """)
        self.assertIn('"GET /orders", s.handleListOrdersV2', out)
        self.assertNotIn('"GET /orders", s.handleListOrders)', out)
        self.assertIn('"POST /orders"', out)

    def test_replace_mode_replaces_the_routes_function(self):
        out = self.merge("""
            package shop

            func (s *Server) orderRoutes(mux *http.ServeMux) {
            	mux.HandleFunc("GET /orders/{id}", s.handleGetOrder)
            }
        """, merge="replace")
        self.assertIn('"GET /orders/{id}"', out)
        self.assertNotIn('"POST /orders"', out)

    def test_declarations_from_other_package_files_are_dropped(self):
        # writeJSON lives in respond.go; the model often echoes it from context.
        out = self.merge("""
            package shop

            func writeJSON(w http.ResponseWriter, status int, data any) {}

            func (s *Server) handleGetOrder(w http.ResponseWriter, r *http.Request) {}
        """)
        self.assertNotIn("func writeJSON", out)
        self.assertIn("func (s *Server) handleGetOrder", out)

    def test_unparseable_snippet_is_an_error(self):
        out, err = merge_into(GO_TASK, GO_BASE, "package shop\n\nfunc broken( {\n")
        self.assertIsNone(out)
        self.assertTrue(err)


class TestApplyEdit(unittest.TestCase):
    def test_full_returns_the_output_unchanged(self):
        self.assertEqual(apply_edit(GO_TASK, "anything", "full"), ("anything", None))

    def test_new_file_is_written_in_full_in_every_format(self):
        for fmt in ["full", "full_merge", "symbol"]:
            with self.subTest(fmt=fmt):
                self.assertEqual(apply_edit(NEW_GO_TASK, "package shop\n", fmt), ("package shop\n", None))

    @unittest.skipUnless(shutil.which("go"), "needs the go toolchain")
    def test_full_merge_keeps_dropped_declarations(self):
        # The model rewrote the file and lost handleCreateOrder.
        out, err = apply_edit(GO_TASK, go("""
            package shop

            import "net/http"

            func (s *Server) handleListOrders(w http.ResponseWriter, r *http.Request) {}
        """), "full_merge")
        self.assertIsNone(err)
        self.assertIn("func (s *Server) handleCreateOrder", out)
        self.assertIn('"POST /orders"', out)


PY_BASE = go('''
    """HTTP handlers for orders."""

    from functools import partial

    from respond import write_json


    def order_routes(s, router):
        router.handle("GET /orders", partial(handle_list_orders, s))
        router.handle("POST /orders", partial(handle_create_order, s))


    def handle_list_orders(s, req):
        return write_json(200, [])


    def handle_create_order(s, req):
        return write_json(201, None)
''')


class TestPythonMerge(unittest.TestCase):
    def merge(self, snippet, merge="additive"):
        out, err = merge_into(PY_TASK, PY_BASE, go(snippet), merge)
        self.assertIsNone(err)
        return out

    def test_same_name_replaces_and_others_are_kept(self):
        out = self.merge("""
            def handle_list_orders(s, req):
                return write_json(418, [])
        """)
        self.assertIn("write_json(418, [])", out)
        self.assertNotIn("write_json(200, [])", out)
        self.assertIn("def handle_create_order", out)
        self.assertIn('"""HTTP handlers for orders."""', out)

    def test_new_name_appends(self):
        out = self.merge("""
            def handle_get_order(s, req, id):
                return write_json(200, None)
        """)
        self.assertLess(out.index("def handle_create_order"), out.index("def handle_get_order"))

    def test_new_imports_go_after_existing_imports(self):
        out = self.merge("""
            from respond import write_json
            from respond import write_not_found

            def handle_get_order(s, req, id):
                return write_not_found("order", id)
        """)
        self.assertEqual(out.count("from respond import write_json"), 1)
        self.assertLess(out.index("from respond import write_not_found"), out.index("def order_routes"))

    def test_additive_keeps_existing_routes(self):
        out = self.merge("""
            def order_routes(s, router):
                router.handle("GET /orders/{id}", partial(handle_get_order, s))
        """)
        for route in ['"GET /orders"', '"POST /orders"', '"GET /orders/{id}"']:
            with self.subTest(route=route):
                self.assertEqual(out.count(route), 1)

    def test_additive_replaces_a_reregistered_route(self):
        out = self.merge("""
            def order_routes(s, router):
                router.handle("GET /orders", partial(handle_list_orders_v2, s))
        """)
        self.assertIn("handle_list_orders_v2", out)
        self.assertNotIn("partial(handle_list_orders, s)", out)
        self.assertIn('"POST /orders"', out)

    def test_replace_mode_replaces_the_routes_function(self):
        out = self.merge("""
            def order_routes(s, router):
                router.handle("GET /orders/{id}", partial(handle_get_order, s))
        """, merge="replace")
        self.assertNotIn('"POST /orders"', out)

    def test_declarations_from_other_fixture_modules_are_dropped(self):
        # write_error lives in respond.py.
        out = self.merge("""
            def write_error(status, code, message):
                return None

            def handle_get_order(s, req, id):
                return None
        """)
        self.assertNotIn("def write_error", out)
        self.assertIn("def handle_get_order", out)

    def test_redefining_a_base_name_that_also_exists_elsewhere_still_replaces(self):
        # The guard only drops names the base does not define.
        base = PY_BASE + "\n\ndef write_error(status, code, message):\n    return 1\n"
        out, err = merge_into(PY_TASK, base, "def write_error(status, code, message):\n    return 2\n")
        self.assertIsNone(err)
        self.assertIn("return 2", out)
        self.assertNotIn("return 1", out)

    def test_decorated_declarations_are_replaced_with_their_decorators(self):
        base = "from dataclasses import dataclass\n\n\n@dataclass\nclass Req:\n    a: str = ''\n"
        out, err = merge_into(PY_TASK, base, "@dataclass\nclass Req:\n    b: str = ''\n")
        self.assertIsNone(err)
        self.assertEqual(out.count("@dataclass"), 1)
        self.assertIn("b: str", out)
        self.assertNotIn("a: str", out)

    def test_unparseable_snippet_is_an_error(self):
        out, err = merge_into(PY_TASK, PY_BASE, "def broken(:\n")
        self.assertIsNone(out)
        self.assertIn("snippet", err)


if __name__ == "__main__":
    unittest.main()

"""Wiring: registering handlers the model wrote but never routed.

Unrouted handlers were 11 of the 54 hand-tagged failures, and --wire is
part of the best configs. The model is only asked for a route when the
original file did not have one; here that question is replaced by a stub.
"""

import asyncio
import textwrap
import unittest
from unittest import mock

from harness import routes_function, unwired_handlers, wire_handler

try:
    import run_eval
except ImportError:  # apple_fm_sdk is macOS-only
    run_eval = None

GO_TASK = {"lang": "go", "target": "order_handlers.go"}
PY_TASK = {"lang": "python", "target": "order_handlers.py"}


def src(text):
    return textwrap.dedent(text).lstrip()


GO = src("""
    package shop

    func (s *Server) orderRoutes(mux *http.ServeMux) {
    	mux.HandleFunc("GET /orders", s.handleListOrders)
    }

    func (s *Server) handleListOrders(w http.ResponseWriter, r *http.Request) {}

    func (s *Server) handleGetOrder(w http.ResponseWriter, r *http.Request) {}
""")

PY = src("""
    def order_routes(s, router):
        router.handle("GET /orders", partial(handle_list_orders, s))


    def handle_list_orders(s, req):
        return None


    def handle_get_order(s, req):
        return None
""")


class TestFindingHandlers(unittest.TestCase):
    def test_unwired_handlers(self):
        self.assertEqual(unwired_handlers(GO_TASK, GO), ["handleGetOrder"])
        self.assertEqual(unwired_handlers(PY_TASK, PY), ["handle_get_order"])

    def test_a_handler_called_anywhere_counts_as_wired(self):
        content = GO + "\nfunc (s *Server) other() { s.handleGetOrder(nil, nil) }\n"
        self.assertEqual(unwired_handlers(GO_TASK, content), [])

    def test_no_content_or_unknown_language(self):
        self.assertEqual(unwired_handlers(GO_TASK, None), [])
        self.assertEqual(unwired_handlers({"lang": "rust", "target": "x.rs"}, "fn handle_x() {}"), [])

    def test_routes_function(self):
        self.assertEqual(routes_function(GO_TASK, GO),
                         ("orderRoutes", '\tmux.HandleFunc("GET /orders", s.handleListOrders)\n'))
        name, body = routes_function(PY_TASK, PY)
        self.assertEqual(name, "order_routes")
        self.assertIn('"GET /orders"', body)
        self.assertIsNone(routes_function(GO_TASK, "package shop\n"))


class TestWireHandler(unittest.TestCase):
    def test_appends_after_the_last_registration(self):
        for task, content, line in [
            (GO_TASK, GO, '\tmux.HandleFunc("GET /orders/{id}", s.handleGetOrder)\n}'),
            (PY_TASK, PY, '    router.handle("GET /orders/{id}", partial(handle_get_order, s))\n\n\ndef'),
        ]:
            with self.subTest(lang=task["lang"]):
                handler = unwired_handlers(task, content)[0]
                out, note = wire_handler(task, content, handler, "GET /orders/{id}")
                self.assertEqual(note, f"wired GET /orders/{{id}} -> {handler}")
                self.assertIn(line, out)
                self.assertEqual(unwired_handlers(task, out), [])

    def test_repoints_a_route_held_by_a_handler_the_original_did_not_have(self):
        # The model registered the route to a handler it later renamed.
        content = GO.replace("s.handleListOrders)", "s.handleOrdersV1)")
        out, note = wire_handler(GO_TASK, content, "handleListOrders", "GET /orders")
        self.assertEqual(note, "repointed GET /orders -> handleListOrders")
        self.assertIn('"GET /orders", s.handleListOrders)', out)

    def test_never_steals_a_route_from_an_original_handler(self):
        # handleListOrders is in the real fixture, so GET /orders stays its route.
        self.assertEqual(wire_handler(GO_TASK, GO, "handleGetOrder", "GET /orders"), (GO, None))

    def test_no_repoint_leaves_a_registered_route_alone(self):
        content = GO.replace("s.handleListOrders)", "s.handleOrdersV1)")
        self.assertEqual(wire_handler(GO_TASK, content, "handleListOrders", "GET /orders", repoint=False),
                         (content, None))

    def test_empty_routes_function(self):
        content = "package shop\n\nfunc (s *Server) userRoutes(mux *http.ServeMux) {\n}\n"
        out, _ = wire_handler(GO_TASK, content, "handleX", "GET /x")
        self.assertTrue(out.endswith('\tmux.HandleFunc("GET /x", s.handleX)\n}\n'))

    def test_no_routes_function(self):
        content = "package shop\n\nfunc (s *Server) handleX(w, r) {}\n"
        self.assertEqual(wire_handler(GO_TASK, content, "handleX", "GET /x"), (content, None))


@unittest.skipIf(run_eval is None, "needs apple_fm_sdk")
class TestWire(unittest.TestCase):
    def wire(self, task, content, route=None):
        ask = mock.AsyncMock(return_value=route)
        with mock.patch.object(run_eval, "ask_route", ask):
            out, notes = asyncio.run(run_eval.wire(None, task, content))
        return out, notes, ask

    def test_restores_an_original_route_without_asking(self):
        # The model dropped the POST /orders registration but kept the handler.
        content = GO + "\nfunc (s *Server) handleCreateOrder(w http.ResponseWriter, r *http.Request) {}\n"
        content = content.replace("func (s *Server) handleGetOrder(w http.ResponseWriter, r *http.Request) {}\n", "")
        out, notes, ask = self.wire(GO_TASK, content)
        self.assertEqual(notes, ["restored POST /orders -> handleCreateOrder"])
        self.assertIn('mux.HandleFunc("POST /orders", s.handleCreateOrder)', out)
        ask.assert_not_called()

    def test_asks_for_a_new_handler(self):
        out, notes, ask = self.wire(GO_TASK, GO, "GET /orders/{id}")
        ask.assert_called_once()
        self.assertEqual(notes, ["wired GET /orders/{id} -> handleGetOrder"])
        self.assertIn('"GET /orders/{id}", s.handleGetOrder', out)

    def test_records_when_the_model_gives_no_route(self):
        out, notes, _ = self.wire(PY_TASK, PY, None)
        self.assertEqual((out, notes), (PY, ["no route for handle_get_order"]))

    def test_nothing_to_do(self):
        for content in [None, "package shop\n"]:
            with self.subTest(content=content):
                out, notes, ask = self.wire(GO_TASK, content)
                self.assertEqual((out, notes), (content, []))
                ask.assert_not_called()


@unittest.skipIf(run_eval is None, "needs apple_fm_sdk")
class TestCleanOutput(unittest.TestCase):
    def test_strips_wrappers(self):
        body = "package shop\n\nfunc a() {}"
        cases = {
            "nothing": (body, []),
            "fence": (f"```go\n{body}\n```", ["fence"]),
            "delimiters": (f"=== order_handlers.go ===\n{body}\n=== end order_handlers.go ===", ["delimiter"]),
            "both, nested": (f"```\n=== order_handlers.go ===\n{body}\n=== end order_handlers.go ===\n```",
                             ["delimiter", "fence"]),
            "blank lines around": (f"\n\n```go\n\n{body}\n\n```\n\n", ["fence"]),
            "only an opening fence": (f"```go\n{body}", ["fence"]),
        }
        for name, (text, removed) in cases.items():
            with self.subTest(name):
                self.assertEqual(run_eval.clean_output(text), (body + "\n", removed))

    def test_keeps_fences_and_delimiters_inside_the_file(self):
        body = 'package shop\n\nconst doc = `\n```\n=== x ===\n`\n\nfunc a() {}'
        self.assertEqual(run_eval.clean_output(body), (body + "\n", []))

    def test_does_not_strip_prose(self):
        # Prose around the code is recorded as a failure, not cleaned up.
        text = "Here is the file:\n```go\npackage shop\n```"
        self.assertEqual(run_eval.clean_output(text), ("Here is the file:\n```go\npackage shop\n", ["fence"]))

    def test_empty_output(self):
        self.assertEqual(run_eval.clean_output("```\n```"), ("\n", ["fence"]))


if __name__ == "__main__":
    unittest.main()

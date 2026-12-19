"""Repair: mechanical fixes applied to model output before grading.

Repair never sees the hidden tests, so each fix must be safe on code that
is already correct. Every class here checks both that a fix fires on the
failure it targets and that it leaves correct code alone.
"""

import shutil
import textwrap
import unittest
from pathlib import Path

from harness import FIXERS, balance_braces, blank_unused, python_fix_imports, repair


def src(text):
    return textwrap.dedent(text).lstrip()


class TestBalanceBraces(unittest.TestCase):
    def test_closes_a_function_before_the_next_declaration(self):
        # The most common syntax failure: the model drops the closing brace
        # of the function before one it appends.
        text, n = balance_braces(src("""
            func a() {
            	if x {
            		y()
            	}

            func b() {}
        """))
        self.assertEqual(n, 1)
        self.assertEqual(text, "func a() {\n\tif x {\n\t\ty()\n\t}\n\n}\nfunc b() {}\n")

    def test_inserts_above_the_doc_comment(self):
        text, n = balance_braces("func a() {\n\tx()\n// b does things.\nfunc b() {}\n")
        self.assertEqual(n, 1)
        self.assertIn("\tx()\n}\n// b does things.\nfunc b() {}", text)

    def test_closes_at_end_of_file(self):
        text, n = balance_braces("func a() {\n\tfor {\n\t\tx()\n\n\n")
        self.assertEqual(n, 2)
        self.assertTrue(text.endswith("\t\tx()\n}\n}\n"))

    def test_ignores_braces_in_strings_runes_and_comments(self):
        cases = {
            "string": 'func a() {\n\ts := "{{"\n}\n',
            "escaped quote": 'func a() {\n\ts := "\\"{"\n}\n',
            "rune": "func a() {\n\tr := '{'\n}\n",
            "raw string": "func a() {\n\ts := `{`\n}\n",
            "line comment": "func a() {\n\t// {\n}\n",
            "block comment": "func a() {\n\t/* { */\n}\n",
            "multiline block comment": "func a() {\n\t/*\n{\n*/\n}\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.assertEqual(balance_braces(text), (text, 0))

    def test_leaves_balanced_code_alone(self):
        text = src("""
            type T struct {
            	A int
            }

            func (t T) M() map[string]int {
            	return map[string]int{"a": t.A}
            }
        """)
        self.assertEqual(balance_braces(text), (text, 0))


class TestBlankUnused(unittest.TestCase):
    def test_rewrites_each_declaration_form(self):
        cases = [
            ("for key, v := range m {", "key", "for _, v := range m {"),
            ("for i, v := range xs {", "v", "for i, _ := range xs {"),
            ("\tx := f()", "x", "\t_ = f()"),
            ("\tu, ok := s.users.Get(id)", "u", "\t_, ok := s.users.Get(id)"),
            ("\tu, ok := s.users.Get(id)", "ok", "\tu, _ := s.users.Get(id)"),
        ]
        for line, name, want in cases:
            with self.subTest(line=line, name=name):
                text, n = blank_unused(line, [("x.go", 1, f"declared and not used: {name}")])
                self.assertEqual((text, n), (want, 1))

    def test_ignores_other_errors_and_bad_line_numbers(self):
        text = "\tx := f()"
        errors = [("x.go", 1, "undefined: y"), ("x.go", 9, "declared and not used: x")]
        self.assertEqual(blank_unused(text, errors), (text, 0))

    def test_matches_whole_names_only(self):
        # "id" is unused, but the line declares "idx".
        text = "\tidx := 3"
        self.assertEqual(blank_unused(text, [("x.go", 1, "declared and not used: id")]), (text, 0))


PY_TASK = {"lang": "python", "target": "order_handlers.py"}


class TestPythonFixImports(unittest.TestCase):
    def test_imports_fixture_and_stdlib_names(self):
        text, added = python_fix_imports(PY_TASK, src('''
            """Handlers."""


            def handle(s, req):
                return write_json(200, json.dumps({}))
        '''))
        self.assertEqual(added, ["json", "write_json"])
        self.assertIn('"""Handlers."""\nimport json\nfrom respond import write_json\n', text)

    def test_inserts_after_existing_imports(self):
        text, _ = python_fix_imports(PY_TASK, "from functools import partial\n\n\ndef f():\n    return write_json\n")
        self.assertTrue(text.startswith("from functools import partial\nfrom respond import write_json\n"))

    def test_leaves_bound_names_alone(self):
        text = src("""
            from respond import write_json


            def f(write_error, items):
                format_id = lambda p, n: p
                for x in items:
                    pass
                try:
                    pass
                except ValueError as e:
                    return write_json, write_error, format_id, x, e
        """)
        self.assertEqual(python_fix_imports(PY_TASK, text), (text, []))

    def test_skips_unknown_names(self):
        text = "def f():\n    return write_conflict(409)\n"
        self.assertEqual(python_fix_imports(PY_TASK, text), (text, []))

    def test_leaves_unparseable_text_unchanged(self):
        self.assertEqual(python_fix_imports(PY_TASK, "def f(:\n"), ("def f(:\n", []))


GO_TASK = {"lang": "go", "target": "order_handlers.go"}
HAVE_GO_TOOLS = shutil.which("go") and Path(FIXERS["go"][0]).exists()


@unittest.skipUnless(HAVE_GO_TOOLS, "needs go and goimports")
class TestGoRepair(unittest.TestCase):
    """End to end on the real fixture: merge, braces, goimports, unused
    variables, then a compile."""

    def test_repairs_a_broken_full_merge_reply(self):
        # Missing closing brace, missing "strings" import, unused variable.
        reply = src("""
            package shop

            import "net/http"

            func (s *Server) handleGetOrder(w http.ResponseWriter, r *http.Request) {
            	id := strings.TrimSpace(r.PathValue("id"))
            	extra := 1
            	o, ok := s.orders.Get(id)
            	if !ok {
            		writeNotFound(w, "order", id)
            		return
            	}
            	writeJSON(w, http.StatusOK, o)

            func (s *Server) orderRoutes(mux *http.ServeMux) {
            	mux.HandleFunc("GET /orders/{id}", s.handleGetOrder)
            }
        """)
        content, notes = repair(GO_TASK, reply, "full_merge")
        self.assertEqual(notes, ["braces+1", "imports", "unused-1"])
        self.assertIn('"strings"', content)
        self.assertIn("_ = 1", content)
        self.assertIn('"POST /orders"', content)  # merge kept the existing routes

    def test_leaves_correct_code_unchanged(self):
        fixture = (Path(__file__).parent.parent / "fixtures" / "go" / GO_TASK["target"]).read_text()
        content, notes = repair(GO_TASK, fixture, "full")
        self.assertEqual(notes, [])
        self.assertEqual(content, fixture)

    def test_unmergeable_reply_returns_none(self):
        content, _ = repair(GO_TASK, "package shop\n\nfunc broken( {\n", "full_merge")
        self.assertIsNone(content)


if __name__ == "__main__":
    unittest.main()

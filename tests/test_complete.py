"""complete.py: span selection, cursor placement and completion cleanup."""

import unittest

from complete import candidate_spans, fim_prefix, normalize, postprocess, split_at

GO = [
    "package shop",                                       # 0
    "",                                                   # 1
    "func (s *Server) handleGetOrder(w, r) {",            # 2
    '\tid := r.PathValue("id")',                          # 3
    "\to, ok := s.orders.Get(id)",                        # 4
    "\tif !ok {",                                         # 5
    '\t\twriteNotFound(w, "order", id)',                  # 6
    "\t\treturn",                                         # 7
    "\t}",                                                # 8
    "\t// done",                                          # 9
    "\twriteJSON(w, http.StatusOK, o)",                   # 10
    "}",                                                  # 11
]


class TestSpans(unittest.TestCase):
    def test_single_lines_skip_unindented_closing_and_comment_lines(self):
        spans = candidate_spans(GO, set(range(len(GO))), 1)
        self.assertEqual([s for s, _ in spans], [3, 4, 5, 6, 7, 10])

    def test_only_added_lines_count(self):
        self.assertEqual(candidate_spans(GO, {4, 5, 6}, 1), [(4, 5), (5, 6), (6, 7)])
        self.assertEqual(candidate_spans(GO, {4, 5, 6}, 3), [(4, 7)])

    def test_multi_line_spans_must_start_and_end_on_logic(self):
        spans = candidate_spans(GO, set(range(len(GO))), 3)
        self.assertIn((4, 7), spans)
        self.assertNotIn((6, 9), spans)  # ends on "\t}"
        self.assertNotIn((9, 12), spans)  # starts on a comment

    def test_split_puts_the_cursor_after_the_indentation(self):
        prefix, expected, suffix = split_at(GO, 4, 6)
        self.assertTrue(prefix.endswith('\tid := r.PathValue("id")\n\t'))
        self.assertEqual(expected, "o, ok := s.orders.Get(id)\n\tif !ok {")
        self.assertTrue(suffix.startswith('\n\t\twriteNotFound(w, "order", id)'))
        self.assertEqual(prefix + expected + suffix, "\n".join(GO))


class TestPostprocess(unittest.TestCase):
    def setUp(self):
        self.prefix, _, self.suffix = split_at(GO, 4, 5)

    def clean(self, text):
        return postprocess(text, self.prefix, self.suffix)

    def test_plain_completion_is_kept(self):
        self.assertEqual(self.clean("o, ok := s.orders.Get(id)\n"), ("o, ok := s.orders.Get(id)", []))

    def test_strips_fences_and_indentation_of_the_first_line(self):
        self.assertEqual(self.clean("```go\n\to, ok := s.orders.Get(id)\n```"),
                         ("o, ok := s.orders.Get(id)", ["fence"]))

    def test_cuts_where_it_runs_into_the_code_after_the_cursor(self):
        text, notes = self.clean("o, ok := s.orders.Get(id)\n\tif !ok {\n\t\treturn\n")
        self.assertEqual(text, "o, ok := s.orders.Get(id)")
        self.assertEqual(notes, ["cut-suffix-overlap"])

    def test_cuts_an_echo_of_the_code_before_the_cursor(self):
        text, notes = self.clean('package shop\n\nfunc (s *Server) handleGetOrder(w, r) {\n\tid := r.PathValue("id")\n'
                                 "\to, ok := s.orders.Get(id)\n\tif !ok {\n")
        self.assertEqual(text, "o, ok := s.orders.Get(id)")
        self.assertEqual(notes, ["cut-prefix-echo", "cut-suffix-overlap"])

    def test_a_trivial_first_line_that_matches_the_suffix_is_kept(self):
        # A closing brace at the very start can be the completion itself.
        prefix, _, suffix = split_at(GO, 7, 8)
        self.assertEqual(postprocess("return\n", prefix, suffix), ("return", []))
        prefix, _, suffix = split_at(GO, 6, 8)
        text, _ = postprocess('writeNotFound(w, "order", id)\n\t\treturn\n\t}\n', prefix, suffix)
        self.assertEqual(text, 'writeNotFound(w, "order", id)\n\t\treturn')

    def test_cuts_an_echoed_cursor_marker(self):
        text, notes = self.clean('\tid := r.PathValue("id")\n\t<CURSOR>o, ok := s.orders.Get(id)\n')
        self.assertEqual(text, "o, ok := s.orders.Get(id)")
        self.assertEqual(notes, ["cut-cursor-echo"])

    def test_normalize_ignores_whitespace(self):
        self.assertEqual(normalize("a :=  b\n\tc"), normalize("a := b c"))


class TestFimPrefix(unittest.TestCase):
    def test_without_context_the_prefix_is_unchanged(self):
        span = {"task": {"lang": "go", "target": "x.go", "context": ["respond.go"]}, "prefix": "package shop\n\t"}
        self.assertEqual(fim_prefix(span, False), "package shop\n\t")

    def test_context_files_come_first_as_comments(self):
        task = {"lang": "python", "target": "order_handlers.py", "context": ["ids.py", "missing.py"]}
        out = fim_prefix({"task": task, "prefix": "def f():\n    "}, True)
        self.assertTrue(out.startswith("# Path: ids.py\n# "))
        self.assertTrue(out.endswith("\n\n# Path: order_handlers.py\ndef f():\n    "))
        self.assertNotIn("missing.py", out)  # files that do not exist are skipped
        body = out.split("# Path: order_handlers.py")[0]
        self.assertTrue(all(ln.startswith("#") for ln in body.strip().split("\n")))


if __name__ == "__main__":
    unittest.main()

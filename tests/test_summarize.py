"""summarize_failure: the short error summary a retry prompt shows the model.

The logs below are trimmed from real recorded failures (results/20261219-*),
with temp-dir paths shortened.
"""

import unittest

from harness import LOG_TAIL, MAX_ERROR_LINES, compile_errors, python_errors, summarize_failure

GO_TASK = {"lang": "go", "target": "health.go"}
PY_TASK = {"lang": "python", "target": "health.py"}
TMP = "/private/var/folders/xx/T/fmeval-task-abc/repo"
PYLIB = "/Users/me/.pyenv/versions/3.11.8/lib/python3.11"

GO_BUILD_FAIL = """\
FAIL	example.com/shop [build failed]
FAIL
# example.com/shop [example.com/shop.test]
./health.go:25:16: cannot use "ok" (untyped string constant) as int value in map literal
./health.go:25:16: cannot use "ok" (untyped string constant) as int value in map literal
health.go:31: undefined: s
"""

GO_TEST_FAIL = """\
--- FAIL: TestHiddenOrderStoreListByUser (0.00s)
    --- FAIL: TestHiddenOrderStoreListByUser/none (0.00s)
        hidden_order_store_list_by_user_test.go:23: ListByUser returned nil, want an empty slice
        body: {"data":null}
=== RUN   TestOther
ok  	unrelated noise
FAIL
FAIL	example.com/shop	0.007s
FAIL
"""

PY_IMPORT_ERROR = f"""\
ERROR: test_hidden_user_orders_handler (unittest.loader._FailedTest.test_hidden_user_orders_handler)
----------------------------------------------------------------------
ImportError: Failed to import test module: test_hidden_user_orders_handler
Traceback (most recent call last):
  File "{PYLIB}/unittest/loader.py", line 362, in _get_module_from_name
    __import__(name)
  File "{TMP}/test_hidden_user_orders_handler.py", line 8, in <module>
    from user_orders import user_order_routes
  File "{TMP}/user_orders.py", line 3, in <module>
    from order_handlers import handle_list_user_orders
ImportError: cannot import name 'handle_list_user_orders' from 'order_handlers' ({TMP}/order_handlers.py)


----------------------------------------------------------------------
Ran 12 tests in 0.003s

FAILED (errors=1)
"""

PY_TYPE_ERROR = f"""\
ERROR: test_format_id_cases (test_ids.TestFormatID.test_format_id_cases)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "{TMP}/test_ids.py", line 15, in test_format_id_cases
    with self.subTest(c["prefix"], c["n"]):
         ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "{PYLIB}/contextlib.py", line 301, in helper
    return _GeneratorContextManager(func, args, kwds)
TypeError: TestCase.subTest() takes from 1 to 2 positional arguments but 3 were given

----------------------------------------------------------------------
Ran 12 tests in 0.004s

FAILED (errors=1)
"""


def result(status, log):
    return {"status": status, "log_tail": log}


class TestCompileErrors(unittest.TestCase):
    def test_go_errors_are_parsed_and_deduplicated(self):
        self.assertEqual(compile_errors(GO_TASK, GO_BUILD_FAIL), [
            ("health.go", 25, 'cannot use "ok" (untyped string constant) as int value in map literal'),
            ("health.go", 31, "undefined: s"),
        ])

    def test_python_errors_use_the_innermost_fixture_frame(self):
        # Stdlib frames (contextlib, unittest.loader) are skipped.
        self.assertEqual(python_errors(PY_IMPORT_ERROR), [
            ("user_orders.py", 3, "ImportError: cannot import name 'handle_list_user_orders' from "
                                  f"'order_handlers' ({TMP}/order_handlers.py)"),
        ])
        self.assertEqual(python_errors(PY_TYPE_ERROR), [
            ("test_ids.py", 15, "TypeError: TestCase.subTest() takes from 1 to 2 positional arguments but 3 were given"),
        ])


class TestSummarizeFailure(unittest.TestCase):
    def test_go_build_fail_lists_each_error_once(self):
        self.assertEqual(summarize_failure(GO_TASK, result("build_fail", GO_BUILD_FAIL)),
                         "The code does not compile:\n"
                         '- health.go line 25: cannot use "ok" (untyped string constant) as int value in map literal\n'
                         "- health.go line 31: undefined: s")

    def test_build_fail_caps_the_error_list(self):
        log = "".join(f"./health.go:{n}:1: undefined: x{n}\n" for n in range(1, 40))
        summary = summarize_failure(GO_TASK, result("build_fail", log))
        self.assertEqual(summary.count("\n- "), MAX_ERROR_LINES)

    def test_unparsed_build_fail_falls_back_to_the_log_tail(self):
        log = "x" * (LOG_TAIL + 500)
        self.assertEqual(summarize_failure(GO_TASK, result("build_fail", log)),
                         "The code does not compile:\n" + "x" * LOG_TAIL)

    def test_go_test_fail_keeps_fail_and_assertion_lines_only(self):
        self.assertEqual(summarize_failure(GO_TASK, result("test_fail", GO_TEST_FAIL)),
                         "Some tests fail:\n"
                         "--- FAIL: TestHiddenOrderStoreListByUser (0.00s)\n"
                         "--- FAIL: TestHiddenOrderStoreListByUser/none (0.00s)\n"
                         "hidden_order_store_list_by_user_test.go:23: ListByUser returned nil, want an empty slice\n"
                         'body: {"data":null}')

    def test_fail_on_correct_says_the_expected_values_are_wrong(self):
        for task, log in [(GO_TASK, GO_TEST_FAIL), (PY_TASK, PY_TYPE_ERROR)]:
            with self.subTest(lang=task["lang"]):
                summary = summarize_failure(task, result("fail_on_correct", log))
                self.assertTrue(summary.startswith("Your tests fail against the correct implementation"))

    def test_python_import_error_is_a_compile_error(self):
        self.assertEqual(summarize_failure(PY_TASK, result("build_fail", PY_IMPORT_ERROR)),
                         "The code does not compile:\n"
                         "- user_orders.py line 3: ImportError: cannot import name 'handle_list_user_orders' "
                         f"from 'order_handlers' ({TMP}/order_handlers.py)")

    def test_python_test_fail_lists_failing_tests_and_errors(self):
        self.assertEqual(summarize_failure(PY_TASK, result("test_fail", PY_TYPE_ERROR)),
                         "Some tests fail:\n"
                         "ERROR: test_format_id_cases (test_ids.TestFormatID.test_format_id_cases)\n"
                         "- test_ids.py line 15: TypeError: TestCase.subTest() takes from 1 to 2 positional "
                         "arguments but 3 were given")

    def test_missed_mutant_names_the_replaced_files(self):
        task = {**GO_TASK, "mutants": [{"replaces": "order_store.go"}, {"replaces": "ids.go"},
                                       {"replaces": "order_store.go"}]}
        summary = summarize_failure(task, result("missed_mutant", ""))
        self.assertIn("when ids.go, order_store.go was replaced", summary)

    def test_merge_fail_and_timeout(self):
        self.assertEqual(summarize_failure(PY_TASK, result("merge_fail", "snippet: invalid syntax (line 64)\n")),
                         "Your response could not be parsed as python declarations:\nsnippet: invalid syntax (line 64)")
        self.assertIn("time limit", summarize_failure(GO_TASK, result("timeout", "")))

    def test_prefers_the_full_log_when_there_is_one(self):
        r = {"status": "build_fail", "log_tail": "truncated", "full_log": GO_BUILD_FAIL}
        self.assertIn("health.go line 31", summarize_failure(GO_TASK, r))


if __name__ == "__main__":
    unittest.main()

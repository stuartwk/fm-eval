import unittest

from track import build_key, build_label, score, task_changes, wilson


class TestTrack(unittest.TestCase):
    def test_wilson(self):
        for k, n, lo, hi in [(23, 54, 0.30, 0.56), (0, 10, 0.0, 0.28), (10, 10, 0.72, 1.0)]:
            with self.subTest(k=k, n=n):
                a, b = wilson(k, n)
                self.assertAlmostEqual(a, lo, places=2)
                self.assertAlmostEqual(b, hi, places=2)
        self.assertEqual(wilson(0, 0), (0.0, 1.0))

    def test_score(self):
        self.assertEqual(score({"a": [True, False, True], "b": [False]}), (2, 4))

    def test_task_changes(self):
        old = {"same": [True, False], "up": [False, False], "gone": [True]}
        new = {"same": [False, True], "up": [True, False], "added": [False]}
        self.assertEqual(task_changes(old, new),
                         [("added", "-", "0/1"), ("gone", "1/1", "-"), ("up", "0/2", "1/2")])

    def test_task_changes_compares_rates_not_counts(self):
        self.assertEqual(task_changes({"t": [True, True, False]}, {"t": [True]}), [("t", "2/3", "1/1")])
        self.assertEqual(task_changes({"t": [True, True, True]}, {"t": [True]}), [])

    def test_build_key(self):
        entry = {"os_build": "26C62", "framework_version": "2.2.12.2", "sdk_version": "0.2.1", "x": 1}
        self.assertEqual(build_key(entry), ("26C62", "2.2.12.2", "0.2.1"))
        self.assertEqual(build_label(entry), "26C62/fw 2.2.12.2/SDK 0.2.1")

    def test_entries_without_a_framework_version_are_their_own_build(self):
        old = {"os_build": "26A434", "sdk_version": "0.2.1"}
        self.assertEqual(build_key(old), ("26A434", None, "0.2.1"))
        self.assertEqual(build_label(old), "26A434/fw ?/SDK 0.2.1")
        self.assertNotEqual(build_key(old), build_key({**old, "framework_version": "2.2.12.2"}))


if __name__ == "__main__":
    unittest.main()

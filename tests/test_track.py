import unittest

from track import build_key, score, task_changes, wilson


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
        self.assertEqual(build_key({"os_build": "26C62", "sdk_version": "0.2.1", "x": 1}), ("26C62", "0.2.1"))


if __name__ == "__main__":
    unittest.main()

import unittest
import watch


class Watch(unittest.TestCase):
    def test_reset(self):
        self.assertIsNone(watch.change([1, 94, 500], [550, 1, 1000]))
        self.assertEqual(watch.change([1, 1, 500], [330, 3, 501]), 2)
        self.assertIsNone(watch.change([1, 30, 500], [330, 29, 500]))

    def test_mix(self):
        t = 1800000000
        groups = {("A", "m"): [(t - 10, 2), (t + 2, 4)], ("B", "n"): [(t + 1, 20)]}
        self.assertEqual(watch.compare(groups, t, t + 100)[:3], (1, 200, 400))

    def test_no_calls(self):
        self.assertEqual(watch.compare({}, None, 42)[:3], (0, None, None))

"""Optional, zero-evaluation validation of native metadata and deterministic initial proposals."""

import unittest

from bbob_runner.config import STUDIES
from bbob_runner.native import proposals
from bbob_runner.store import sha


class Openings(unittest.TestCase):
    def test_zero_evaluations_and_reproducible_order(self):
        seed = 35714  # fixture only
        same = STUDIES["same"].SLOTS
        cross = STUDIES["cross"].SLOTS
        one = proposals(same, seed, 1)
        two = proposals(cross, seed, 1)
        self.assertEqual(len(one), 2160)
        self.assertEqual(sha(one), sha(two))
        sub = proposals([same[0]], seed, 1)
        self.assertEqual(len(sub), 15)
        self.assertEqual(sub, {k: one[k] for k in sub})
        for entry in one.values():
            d = entry["opening"]["public"]["dimension"]
            self.assertEqual(
                (entry["opening"]["budget"], len(entry["opening"]["x0"])), (100 * d, d)
            )

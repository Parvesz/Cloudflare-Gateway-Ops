import unittest

from select_hagezi_filter import additional_lists_required


class ExistingManagedListCapacityTests(unittest.TestCase):
    def test_reuses_existing_ha_gezi_lists_before_requiring_new_slots(self):
        self.assertEqual(additional_lists_required(246000, 1000, 253), 0)

    def test_only_the_shortfall_counts_as_new_lists(self):
        self.assertEqual(additional_lists_required(300000, 1000, 246), 54)

    def test_returns_zero_when_existing_lists_exceed_target(self):
        self.assertEqual(additional_lists_required(240000, 1000, 253), 0)

    def test_rejects_invalid_capacity_values(self):
        with self.assertRaises(ValueError):
            additional_lists_required(1000, 0, 0)
        with self.assertRaises(ValueError):
            additional_lists_required(1000, 100, -1)


if __name__ == "__main__":
    unittest.main()

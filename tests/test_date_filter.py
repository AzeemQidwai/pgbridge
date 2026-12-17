"""Partial migration by date: the predicate must be inclusive, safe, and survive preflight."""
import unittest
from pgbridge.engine import Column, Table, date_predicate


class DateFilterTests(unittest.TestCase):
    def test_inclusive_bounds(self):
        self.assertEqual(date_predicate("created", "2024-01-01", ""),
                         "\"created\" >= DATE '2024-01-01'")
        # "on or before" keeps the whole last day, timestamps included
        self.assertEqual(date_predicate("created", "", "2024-01-31"),
                         "\"created\" < DATE '2024-02-01'")
        self.assertEqual(date_predicate("created", "2024-02-28", "2024-02-29"),
                         "\"created\" >= DATE '2024-02-28' AND \"created\" < DATE '2024-03-01'")

    def test_rejects_bad_input(self):
        for after, before in [("", ""), ("2024-13-01", ""), ("1 OR 1=1", ""),
                              ("2024-02-01", "2024-01-01")]:
            with self.assertRaises(ValueError):
                date_predicate("created", after, before)
        self.assertIn('"we""ird"', date_predicate('we"ird', "2024-01-01"))

    def test_combines_with_preflight_filter(self):
        t = Table("orders", columns=[Column("created", "timestamp with time zone", True, False),
                                     Column("note", "text", True, False)])
        self.assertEqual(t.date_columns, ["created"])
        self.assertEqual(t.source_filter, "")
        t.date_filter = date_predicate("created", "2024-01-01")
        self.assertEqual(t.source_filter, t.date_filter)
        t.row_filter = '"note" IS NOT NULL'
        self.assertEqual(t.source_filter,
                         "(\"note\" IS NOT NULL) AND (\"created\" >= DATE '2024-01-01')")


if __name__ == "__main__":
    unittest.main()

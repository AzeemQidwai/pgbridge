"""Partial migration by date: the predicate must be inclusive, safe, survive preflight,
and in append mode touch only its own range on the target."""
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from pgbridge.engine import (Column, Connections, MsConfig, Options, PgConfig, Preflight,
                             Table, Transport, Verifier, date_predicate)


def orders(**kw):
    return Table("orders", source_rows=10, target_exists=True, columns=[
        Column("id", "integer", False, True),
        Column("created", "timestamp with time zone", True, False),
        Column("note", "text", True, False)], **kw)


class DateFilterTests(unittest.TestCase):
    def test_inclusive_bounds(self):
        self.assertEqual(date_predicate("created", "2024-01-01", ""),
                         "\"created\" >= DATE '2024-01-01'")
        # "on or before" keeps the whole last day, timestamps included
        self.assertEqual(date_predicate("created", "", "2024-01-31"),
                         "\"created\" < DATE '2024-02-01'")
        self.assertEqual(date_predicate("created", "2024-02-28", "2024-02-29"),
                         "\"created\" >= DATE '2024-02-28' AND \"created\" < DATE '2024-03-01'")

    def test_both_sides_cut_at_the_same_instant(self):
        # timestamptz lands on the target as UTC, so the source bound is UTC too
        self.assertEqual(date_predicate("created", "2024-01-01", utc=True),
                         "\"created\" >= TIMESTAMPTZ '2024-01-01 00:00:00+00'")
        self.assertEqual(date_predicate("cre]ated", "2024-01-01", "2024-01-31", target=True),
                         "[cre]]ated] >= CAST('2024-01-01' AS date) AND "
                         "[cre]]ated] < CAST('2024-02-01' AS date)")

    def test_rejects_bad_input(self):
        for after, before in [("", ""), ("2024-13-01", ""), ("1 OR 1=1", ""),
                              ("2024-02-01", "2024-01-01")]:
            with self.assertRaises(ValueError):
                date_predicate("created", after, before)
        self.assertIn('"we""ird"', date_predicate('we"ird', "2024-01-01"))

    def test_combines_with_preflight_filter(self):
        t = orders()
        self.assertEqual(t.date_columns, ["created"])
        self.assertEqual(t.source_filter, "")
        t.date_range = ["created", "2024-01-01", ""]
        self.assertEqual(t.source_filter, "\"created\" >= TIMESTAMPTZ '2024-01-01 00:00:00+00'")
        t.row_filter = '"note" IS NOT NULL'
        self.assertEqual(t.source_filter, "(\"note\" IS NOT NULL) AND "
                         "(\"created\" >= TIMESTAMPTZ '2024-01-01 00:00:00+00')")
        self.assertFalse(t.appends)
        t.date_append = True
        self.assertTrue(t.appends)


class AppendTests(unittest.TestCase):
    def run_copy(self, table, interrupted=False):
        """Copy one table against fake servers; return the target SQL issued."""
        src, tgt = MagicMock(), MagicMock()
        scur = src.cursor.return_value
        scur.fetchmany.side_effect = [[(1, None, "a")], []]
        tcur = tgt.cursor.return_value
        tcur.rowcount = 4
        with tempfile.TemporaryDirectory() as folder:
            conns = Connections(PgConfig(), MsConfig())
            transfer = Transport(conns, [table], Options(output_dir=folder, clear_target=True))
            transfer.conns.source = MagicMock(return_value=src)
            transfer.conns.target = MagicMock(return_value=tgt)
            if interrupted:
                transfer.force_clear = {table.name}
            with patch("pgbridge.engine.fetch_one", return_value=(1,)):
                transfer._copy_table(transfer.tables[0])
        return [c.args[0] for c in tcur.execute.call_args_list], transfer.results[table.name]

    def test_append_deletes_only_its_range_even_when_clearing_or_recovering(self):
        for interrupted in (False, True):
            table = orders(target_rows=50, date_range=["created", "2024-01-01", ""],
                           date_append=True)
            sql, result = self.run_copy(table, interrupted)
            deletes = [s for s in sql if s.startswith("DELETE")]
            self.assertEqual(deletes, ["DELETE FROM [dbo].[orders] WHERE "
                                       "[created] >= CAST('2024-01-01' AS date)"])
            self.assertEqual((result["append"], result["replaced"], result["rows"]), (True, 4, 1))

    def test_plain_date_filter_still_clears_the_table(self):
        sql, result = self.run_copy(orders(date_range=["created", "2024-01-01", ""]))
        self.assertIn("DELETE FROM [dbo].[orders]", sql)
        self.assertNotIn("append", result)

    def test_preflight_and_verify_expect_older_rows(self):
        table = orders(target_rows=50, date_range=["created", "", "2024-06-30"], date_append=True)
        conns = Connections(PgConfig(), MsConfig())
        issue = Preflight(conns, [table], Options(clear_target=False))._target_not_empty(table)[0]
        self.assertEqual(issue.level, "note")
        with patch("pgbridge.engine.fetch_one", side_effect=[(100,), (10,), (10,)]) as fetch:
            entry = Verifier(conns, [table], Options())._counts(table, None, None)
        self.assertEqual(entry["status"], "ok")
        self.assertTrue(fetch.call_args.args[1].endswith(
            "WHERE [created] < CAST('2024-07-01' AS date)"))


if __name__ == "__main__":
    unittest.main()

import contextlib
import io
import json
import unittest
from unittest import mock

import datastale as ds


def catalog(*versions):
    """Build a stand-in for the catalog from (version, progress, files) rows."""
    items, entries = [], []
    for number, (version, progress, files, *extra) in enumerate(versions):
        umm = {
            "ShortName": "DATA",
            "Version": version,
            "CollectionProgress": progress,
            "VersionDescription": "Changes in " + version,
            "Abstract": "",
            "DOI": {"DOI": "10.1/" + version},
        }
        umm.update(extra[0] if extra else {})
        items.append({"meta": {"concept-id": "C%d" % number}, "umm": umm})
        entries.append({"id": "C%d" % number, "granule_count": files})

    def fetch(path, params):
        assert params["include_non_operational"] == "true"
        if path == "collections.umm_json":
            return {"items": items}
        return {"feed": {"entry": entries}}

    return fetch


def one(version, *rows, name="DATA"):
    fetch = catalog(*[(r + ({"ShortName": name},))[:4] if len(r) == 3 else r for r in rows])
    return ds.check([(name, version)], fetch)[0]


class ParseList(unittest.TestCase):
    def test_formats(self):
        lines = [
            "\ufeffshort_name,version", "# comment", "", "MOD13Q1 006", "ATL08, 006",
            '"Dataset, with comma",1', "TELLUS,RL06 v03", "ALONE",
        ]
        self.assertEqual(
            ds.parse_list(lines),
            [("MOD13Q1", "006"), ("ATL08", "006"), ("Dataset, with comma", "1"),
             ("TELLUS", "RL06 v03"), ("ALONE", "")],
        )


class VersionKey(unittest.TestCase):
    def higher(self, new, old, name=""):
        a, b = ds.version_key(new, name), ds.version_key(old, name)
        self.assertEqual(a[0], b[0])
        self.assertGreater(a[1], b[1])

    def test_order(self):
        self.higher("010", "9")
        self.higher("2.1", "2.0")
        self.higher("RL06.3v04", "RL06.1v04")
        self.higher("V4r5", "V4r4")
        self.higher("Edition4.1", "Edition4")
        self.higher("V4-51", "V4-20")

    def test_modis(self):
        self.higher("7", "61", "MYD10A1F")
        self.higher("7", "061", "MOD09")
        self.higher("6.1NRT", "6NRT", "MYD03")
        self.assertEqual(ds.version_key("061", "MOD13Q1"), ds.version_key("6.1", "MOD13Q1"))
        self.assertEqual(ds.version_key("61NRT", "MYD03"), ds.version_key("6.1NRT", "MYD03"))
        self.higher("6", "53", "g3bt")
        self.higher("033", "18", "GLA01")

    def test_same_version_written_differently(self):
        for a, b in [("006", "6"), ("2.0", "002"), ("V3", "3"), ("RL06 v03", "RL06v03")]:
            self.assertEqual(ds.version_key(a), ds.version_key(b))

    def test_not_comparable(self):
        self.assertIsNone(ds.version_key("alpha"))
        self.assertNotEqual(ds.version_key("6.1")[0], ds.version_key("6.1NRT")[0])


class Judge(unittest.TestCase):
    def test_current(self):
        r = one("2", ("001", "DEPRECATED", 0), ("002", "ACTIVE", 5))
        self.assertEqual((r["status"], r["newest_version"], r["notes"]), (ds.CURRENT, "002", []))

    def test_newer_carries_caution_description_and_link(self):
        r = one("001", ("001", "COMPLETE", 5), ("002", "ACTIVE", 5))
        self.assertEqual(r["status"], ds.NEWER)
        self.assertIn(ds.CAUTION, r["notes"])
        self.assertEqual(r["what_changed"], "Changes in 002")
        self.assertEqual(r["link"], "https://doi.org/10.1/002")

    def test_no_longer_offered(self):
        r = one("001", ("001", "DEPRECATED", 0), ("002", "DEPRECATED", 0), ("003", "ACTIVE", 5))
        self.assertEqual((r["status"], r["newest_version"]), (ds.GONE, "003"))

    def test_deprecated_but_files_remain(self):
        r = one("001", ("001", "DEPRECATED", 9), ("002", "ACTIVE", 5))
        self.assertEqual(r["status"], ds.NEWER)

    def test_superseded_without_successor(self):
        self.assertEqual(one("001", ("001", "SUPERSEDED", 9))["status"], ds.UNKNOWN)

    def test_higher_version_not_ready(self):
        self.assertEqual(
            one("001", ("001", "ACTIVE", 9), ("002", "PLANNED", 0))["status"], ds.CURRENT)
        self.assertEqual(
            one("001", ("001", "ACTIVE", 9), ("002", "ACTIVE", 0))["status"], ds.UNKNOWN)

    def test_near_real_time_is_separate(self):
        rows = (("6.1", "ACTIVE", 9), ("6.1NRT", "ACTIVE", 9), ("6NRT", "ACTIVE", 9))
        self.assertEqual(one("6.1", *rows)["status"], ds.CURRENT)
        self.assertEqual(one("6NRT", *rows)["newest_version"], "6.1NRT")

    def test_versions_that_cannot_be_ordered(self):
        self.assertEqual(
            one("2c", ("2c", "COMPLETE", 9), ("3", "COMPLETE", 9))["status"], ds.UNKNOWN)

    def test_unknown_inputs(self):
        self.assertEqual(one("9", ("001", "ACTIVE", 9))["status"], ds.UNKNOWN)
        self.assertEqual(one("", ("001", "ACTIVE", 9))["status"], ds.UNKNOWN)
        self.assertEqual(ds.check([("X", "1")], catalog())[0]["status"], ds.UNKNOWN)

    def test_same_version_at_two_archives(self):
        r = one("0", ("0", "DEPRECATED", 0), ("0", "ACTIVE", 173))
        self.assertEqual((r["status"], r["notes"]), (ds.CURRENT, []))

    def test_nasa_notice(self):
        text = ("The DATA Version 1 product was decommissioned on July 31, 2023. Users are "
                "encouraged to use the [Version 2](https://doi.org/x) product. Other text here.")
        self.assertEqual(
            ds.find_notice(text),
            "The DATA Version 1 product was decommissioned on July 31, 2023. "
            "Users are encouraged to use the Version 2 product.")


class Failures(unittest.TestCase):
    def test_one_failure_does_not_stop_the_rest(self):
        good = catalog(("1", "ACTIVE", 2))

        def fetch(path, params):
            if params["short_name"] == "BAD":
                raise ds.CatalogError("no answer")
            return good(path, params)

        bad, ok = ds.check([("BAD", "1"), ("DATA", "1")], fetch)
        self.assertEqual((bad["status"], bad["lookup_failed"]), (ds.UNKNOWN, True))
        self.assertEqual(ok["status"], ds.CURRENT)

    def test_unexpected_answer(self):
        r = ds.check([("DATA", "1")], lambda path, params: {"errors": ["x"]})[0]
        self.assertTrue(r["lookup_failed"])

    def test_control_characters_removed(self):
        self.assertEqual(ds.clean("a\x1b[31m\n b"), "a[31m b")


class CommandLine(unittest.TestCase):
    def run_main(self, results, *args):
        out = io.StringIO()
        with mock.patch.object(ds, "check", return_value=results), \
                mock.patch("sys.stdin", io.StringIO("DATA 1\n")), \
                contextlib.redirect_stdout(out):
            code = ds.main(["-", *args])
        return code, out.getvalue()

    def test_exit_codes_and_formats(self):
        newer = one("1", ("1", "ACTIVE", 2), ("2", "ACTIVE", 2))
        newer = dict(newer, lookup_failed=False)
        self.assertEqual(self.run_main([newer])[0], 0)
        self.assertEqual(self.run_main([newer], "--strict")[0], 1)
        self.assertEqual(self.run_main([dict(newer, lookup_failed=True)])[0], 2)
        code, out = self.run_main([newer], "--format", "json")
        self.assertEqual(json.loads(out)["results"][0]["status"], ds.NEWER)
        self.assertIn("newer version exists", self.run_main([newer])[1])


if __name__ == "__main__":
    unittest.main()

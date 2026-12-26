import contextlib
import io
import json
import os
import tempfile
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


# Real file names from NASA's catalog, plus the older IMERG style without a letter.
FILE_NAMES = [
    ("MOD13Q1.A2026321.h17v01.061.2026341091839.hdf", "MOD13Q1", "061"),
    ("MOD09GA.A2026334.h03v08.007.2026352192115.h5", "MOD09GA", "007"),
    ("MYD10A1.A2026357.h02v09.061.2026359024149.hdf", "MYD10A1", "061"),
    ("VNP46A2.A2026306.h08v14.002.2026307141558.h5", "VNP46A2", "002"),
    ("VJ103DNB.A2018005.0000.021.2021021021644.nc", "VJ103DNB", "021"),
    ("ATL08_20260924222013_01843312_007_01.h5", "ATL08", "007"),
    ("ATL10-01_20181014000347_02350101_007_02.h5", "ATL10", "007"),
    ("ATL11_000103_0333_007_06.h5", "ATL11", "007"),
    ("ATL24_20181014001049_02350102_006_02_002_01.h5", "ATL24", "002"),
    ("GEDI02_A_2025190223019_O37238_01_T09057_02_004_02_V002.h5", "GEDI02_A", "002"),
    ("3B-DAY.MS.MRG.3IMERG.20250930-S000000-E235959.V07B.nc4", "GPM_3IMERGDF", "07"),
    ("3B-DAY.MS.MRG.3IMERG.20190930-S000000-E235959.V06.nc4", "GPM_3IMERGDF", "06"),
    ("3B-HHR-L.MS.MRG.3IMERG.19980101-S000000-E002959.0000.V07B.HDF5", "GPM_3IMERGHHL", "07"),
    ("3B-MO.MS.MRG.3IMERG.19980101-S000000-E235959.01.V07B.HDF5", "GPM_3IMERGM", "07"),
    ("HLS.L30.T55KHQ.2026358T235940.v2.0.B07.tif", "HLSL30", "2.0"),
    ("HLS-VI.S30.T54HYJ.2015332T001732.v2.0.NDVI.tif", "HLSS30_VI", "2.0"),
    ("GLDAS_NOAH025_3H.A20260930.2100.021.nc4", "GLDAS_NOAH025_3H", "2.1"),
    ("GLDAS_NOAH025_M.A201412.020.nc4", "GLDAS_NOAH025_M", "2.0"),
    ("GLDAS_CLSM025_DA1_D_EP.A20260701.022.nc4", "GLDAS_CLSM025_DA1_D_EP", "2.2"),
    ("SMAP_L4_SM_gph_20261223T223000_Vv8013_001.h5", "SPL4SMGP", "8"),
    ("SMAP_L4_C_mdl_20150331T000000_Vv8040_001.h5", "SPL4CMDL", "8"),
    ("SMAP_L3_SM_P_20261224_R19240_001.h5", "SPL3SMP", ""),
    ("SMAP_L3_FT_P_E_20150331_R19240_001.h5", "SPL3FTP_E", ""),
    ("ECOv002_L2T_LSTE_47981_015_24MZV_20261221T143729_0713_01_water.tif", "ECO_L2T_LSTE", "002"),
    ("ECOv002_L3G_ET_ALEXI_13097_009_20201027T142442_0712_01.h5", "ECO_L3G_ET_ALEXI", "002"),
    ("ECOv003_L2T_STARS_12TXR_20190705_01_NDVI.tif", "ECO_L2T_STARS", "003"),
    ("EMIT_L2A_RFL_001_20260831T012520_2624301_059.nc", "EMITL2ARFL", "001"),
    ("EMIT_L2B_FRCOVQC_002_20220810T034103.tif", "EMITL2BFRCOV", "002"),
    ("AST_L1T_00411262026230350_20261226060052_VNIR_B01.tif", "AST_L1T", "004"),
    # Names found in published scripts and notebooks, some renamed or cut to an area.
    ("ECOSTRESS_L2_LSTE_29782_005_20231007T070754_0601_01.h5", "ECO2LSTE", "001"),
    ("ECOSTRESS_L3_ET_PT-JPL_26313_001_20230225T154024_0601_01.h5", "ECO3ETPTJPL", "001"),
    ("ECOSTRESS_L4_ESI_ALEXI_USDA_00437_008_20180803T221525_0502_03.mead.h5", "ECO4ESIALEXIU", "001"),
    ("GEDI02_A_2019110014613_O01991_T04905_02_001_01.h5", "GEDI02_A", "001"),
    ("GEDI01_B_2019108080338_O01964_T05337_02_003_01_sub.h5", "GEDI01_B", "001"),
    ("EMIT_L2A_MASK_001_20230219T202939_2305013_002.nc", "EMITL2ARFL", "001"),
    ("EMIT_L2A_MASK_002_20220810T034103_2222203_001.nc", "EMITL2AMASK", "002"),
    ("EMIT_L2A_RFLUNCERT_001_20240430T101307_2412107_042.nc", "EMITL2ARFL", "001"),
    ("EMIT_L1B_OBS_001_20240430T101307_2412107_042.nc", "EMITL1BRAD", "001"),
    ("HLS.S30.T11TQN.2020001.v1.4.hdf", "HLSS30", "1.4"),
    ("HLS.S30.T16TDL.2019206.v1.4_01.tif", "HLSS30", "1.4"),
    ("3B-DAY.MS.MRG.3IMERG.20150526-S000000-E235959.V07B_TX_clip.nc4", "GPM_3IMERGDF", "07"),
    ("GLDAS_NOAH025_M.A194801.020_Rainf.nc4", "GLDAS_NOAH025_M", "2.0"),
    ("SMAP_L3_SM_P_E_20190723_R19240_001_HEGOUT.h5", "SPL3SMP_E", ""),
    ("SMAP_L3_SM_P_20170902.h5", "SPL3SMP", ""),
    ("VNP46A2.A2024142.h11v06.002.h5", "VNP46A2", "002"),
    ("ATL08_20190928175636_00280506_R002_01_sub_344.h5", "ATL08", "002"),
]


class Files(unittest.TestCase):
    def test_real_names(self):
        for filename, name, version in FILE_NAMES:
            with self.subTest(filename):
                self.assertEqual(ds.recognise(filename), (name, version))

    def test_near_real_time(self):
        for filename in (
            "MOD09GA.A2026335.h11v05.061.NRT.hdf",
            "MOD09GA.A2026335.h11v05.061.2026341122937.NRT.hdf",
        ):
            self.assertEqual(ds.recognise(filename), ("MOD09GA", "061NRT"))

    def test_other_files(self):
        for filename in ("notes.txt", "MOD13Q1.csv", "MOD04_L2.A2001124.1535.hdf", "ATL15_A1_0332_1mo_40km_006_03.nc"):
            self.assertIsNone(ds.recognise(filename))

    def test_scan_and_report(self):
        with tempfile.TemporaryDirectory() as folder:
            os.mkdir(os.path.join(folder, "sub"))
            for path in (
                FILE_NAMES[0][0], "sub/" + FILE_NAMES[0][0].replace("v01", "v02"),
                FILE_NAMES[0][0] + ".xml", "SMAP_L3_SM_P_20261224_R19240_001.h5", "notes.txt", ".hidden",
            ):
                open(os.path.join(folder, path), "w").close()
            counts, unknown = ds.scan_folder(folder)
            self.assertEqual(counts, {("MOD13Q1", "061"): 2, ("SPL3SMP", ""): 1})
            self.assertEqual(unknown, ["notes.txt"])

            out = io.StringIO()
            real_check = ds.check
            fetch = catalog(("009", "ACTIVE", 5, {"ShortName": "SPL3SMP"}))
            with mock.patch.object(ds, "check", lambda entries: real_check(entries, fetch)), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(ds.main([folder, "--format", "json"]), 0)
            report = json.loads(out.getvalue())
            self.assertEqual([r["files"] for r in report["results"]], [2, 1])
            self.assertIn("do not show the version", report["results"][1]["notes"][0])
            self.assertEqual(report["files_not_recognised"], ["notes.txt"])

    def test_nothing_recognised(self):
        with tempfile.TemporaryDirectory() as folder, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(ds.main([folder]), 2)


class Retired(unittest.TestCase):
    def test_confirmed_version(self):
        r = one("06", ("07", "COMPLETE", 5, {"ShortName": "GPM_3IMERGDF"}), name="GPM_3IMERGDF")
        self.assertEqual((r["status"], r["newest_version"]), (ds.GONE, "07"))

    def test_unconfirmed_version_says_what_is_offered(self):
        r = one("02", ("07", "COMPLETE", 5, {"ShortName": "GPM_3IMERGDF"}), name="GPM_3IMERGDF")
        self.assertEqual((r["status"], r["newest_version"]), (ds.UNKNOWN, "07"))
        self.assertEqual(
            r["notes"],
            ["Version 02 is not in NASA's catalog, so it may have been removed or mistyped. "
             "Versions offered: 07."])

    def test_catalog_comes_first(self):
        r = one("06", ("06", "ACTIVE", 5, {"ShortName": "GPM_3IMERGDF"}), name="GPM_3IMERGDF")
        self.assertEqual(r["status"], ds.CURRENT)

    def test_old_modis_versions(self):
        for name, version, expected in (
            ("MOD09GA", "005", ds.GONE), ("MYD35_L2", "5", ds.GONE),
            ("MOD04_L2", "051", ds.GONE), ("MOD021KM", "006", ds.GONE),
            ("MOD021KM", "004", ds.GONE), ("MOD35_L2", "006", ds.GONE),
            ("MOD04_L2", "051NRT", ds.GONE),
            # No NASA page found that shows these were withdrawn.
            ("MOD03", "001", ds.UNKNOWN), ("MYD14", "006NRT", ds.UNKNOWN),
        ):
            with self.subTest(name=name, version=version):
                r = one(version, ("6.1", "ACTIVE", 5, {"ShortName": name}), name=name)
                self.assertEqual((r["status"], r["newest_version"] or "6.1"), (expected, "6.1"))

    def test_entries_are_complete(self):
        for entry in ds.RETIRED:
            self.assertTrue(entry["names"] and entry["versions"] and entry["reason"])
            self.assertTrue(entry["page"] is None or entry["page"].startswith("https://"))

    def test_no_version_is_listed_twice(self):
        seen = [(n, ds.version_key(v, n)) for e in ds.RETIRED for n in e["names"] for v in e["versions"]]
        self.assertEqual(len(seen), len(set(seen)))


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
        self.higher("004", "031", "AST_L1T")
        self.assertEqual(ds.version_key("021", "VJ103DNB"), ds.version_key("2.1", "VJ103DNB"))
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

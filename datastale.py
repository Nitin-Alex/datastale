"""datastale: has NASA published a newer version of the datasets you use?

Give it a list of dataset short names and versions, or a folder of downloaded
files. It looks each dataset up in NASA's public catalog (the Common Metadata
Repository, or CMR) and reports whether a higher-numbered version exists and
whether yours is still offered.

It only reads. It never opens your data files, only looks at their names, and
it sends dataset names to NASA and nothing else.
"""

import argparse
import csv
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

__version__ = "0.1.0"

CMR = "https://cmr.earthdata.nasa.gov/search/"

CURRENT = "current"
NEWER = "newer version exists"
GONE = "no longer offered"
UNKNOWN = "could not tell"

CAUTION = (
    "A higher number does not always mean a replacement. "
    "Read NASA's description before switching."
)

# Collections in these states are not something a user can switch to.
NOT_READY = {"PLANNED", "PREPRINT", "INREVIEW"}

# MODIS writes version 6.1 as "061" or "61", next to plain "7" for version 7.
# So do VIIRS level 1, SAGE III on the space station (g3b), ASTER and WELD (GWELD).
POINTLESS_NAME = re.compile(
    r"(MOD|MYD|MCD|MO\d|MY\d|VNP0[23]|VJ\d0[23]|g3b|AST_|AG5KMMOH|GWELD)", re.I
)
POINTLESS_VERSION = re.compile(r"0?([1-9])([1-9])")

IMERG_NAMES = {
    "DAY": "GPM_3IMERGDF",
    "DAY-E": "GPM_3IMERGDE",
    "DAY-L": "GPM_3IMERGDL",
    "HHR": "GPM_3IMERGHH",
    "HHR-E": "GPM_3IMERGHHE",
    "HHR-L": "GPM_3IMERGHHL",
    "MO": "GPM_3IMERGM",
}

# ECOSTRESS version 1 used other names than later versions do.
ECOSTRESS_1_NAMES = {
    "L1B_GEO": "ECO1BGEO",
    "L1B_RAD": "ECO1BRAD",
    "L1B_MAP_RAD": "ECO1BMAPRAD",
    "L1B_ATT": "ECO1BATT",
    "L2_LSTE": "ECO2LSTE",
    "L2_CLOUD": "ECO2CLD",
    "L3_ET_PT-JPL": "ECO3ETPTJPL",
    "L3_ET_ALEXI": "ECO3ETALEXI",
    "L3_ET_ALEXI_USDA": "ECO3ETALEXIU",
    "L4_ESI_PT-JPL": "ECO4ESIPTJPL",
    "L4_ESI_ALEXI": "ECO4ESIALEXI",
    "L4_ESI_ALEXI_USDA": "ECO4ESIALEXIU",
    "L4_WUE": "ECO4WUE",
}


def emit_name(match):
    """Some EMIT datasets hold several kinds of file."""
    level, kind, version = match[1].upper(), match[2].upper(), match[3]
    kind = kind.replace("UNCERT", "")
    if kind == "OBS":
        kind = "RAD"
    if kind == "MASK" and version == "001":
        kind = "RFL"  # Masks became a dataset of their own in version 2.
    return "EMIT" + level + kind


# How each product family writes its file names. Each rule was checked against
# real names from NASA's catalog. "name" and "version" say how to turn the
# matched groups into a catalog short name and version. A version of None means
# that the file names do not show it.
FILE_RULES = [
    # MODIS and VIIRS: MOD13Q1.A2026321.h17v01.061.2026341091839.hdf
    (
        r"((?:MOD|MYD|MCD|VNP|VJ1|VJ2)\w+)\.[AP]\d{7}\.(?:[^.]+\.)?(\d{3})\.(?:\d{13}(\.NRT)?(?=[._]|$)|(NRT)(?=\.)|(?:hdf|h5|nc)$)",
        lambda m: m[1],
        lambda m: m[2] + ("NRT" if m[3] or m[4] else ""),
    ),
    # ICESat-2: ATL08_20260924222013_01843312_007_01.h5
    (
        r"(?:processed_)?(ATL\d\d(?:QL)?)(?:-0[12])?_\d{14}_\d{8}_R?(\d{3})_\d\d(?=[._\-]\D|$)",
        lambda m: m[1],
        lambda m: m[2],
    ),
    # ATL11 names an orbit range: ATL11_000103_0333_007_06.h5
    (
        r"(?:processed_)?(ATL11)_\d{6}_\d{4}_(\d{3})_\d\d(?=[._\-]\D|$)",
        lambda m: m[1],
        lambda m: m[2],
    ),
    # ATL24 gives the version of its input first, then its own.
    (
        r"(?:processed_)?(ATL24)_\d{14}_\d{8}_\d{3}_\d\d_(\d{3})_\d\d(?=[._\-]\D|$)",
        lambda m: m[1],
        lambda m: m[2],
    ),
    # GEDI levels 1 and 2: GEDI02_A_2025190223019_O37238_01_T09057_02_004_02_V002.h5
    (
        r"(?:processed_)?(GEDI0[12]_[AB])_\d{13}_O\d+_.*_V(\d{3})(?=[._]|$)",
        lambda m: m[1],
        lambda m: m[2],
    ),
    # Version 1 did not say so: GEDI02_A_2019110014613_O01991_T04905_02_001_01.h5
    (
        r"(?:processed_)?(GEDI0[12]_[AB])_\d{13}_O\d+_T\d+_\d\d_\d{3}_\d\d(?=[._]|$)",
        lambda m: m[1],
        lambda m: "001",
    ),
    # IMERG rain and snow: 3B-DAY.MS.MRG.3IMERG.20250930-S000000-E235959.V07B.nc4
    (
        r"3B-((?:DAY|HHR)(?:-[EL])?|MO)\.MS\.MRG\.3IMERG\..*\.V(\d\d)[A-Z]?(?=[._]|$)",
        lambda m: IMERG_NAMES[m[1].upper()],
        lambda m: m[2],
    ),
    # Harmonized Landsat Sentinel-2: HLS.L30.T55KHQ.2026358T235940.v2.0.B07.tif
    (
        r"HLS(-VI)?\.([LS]30)\.T\w{5}\.\d{7}(?:T\d{6})?\.v(\d+\.\d+)(?=[._]|$)",
        lambda m: "HLS" + m[2] + ("_VI" if m[1] else ""),
        lambda m: m[3],
    ),
    # GLDAS: GLDAS_NOAH025_3H.A20260930.2100.021.nc4
    (
        r"(GLDAS_\w+)\.A\d{6,8}\.(?:\d{4}\.)?0(\d)(\d)(?=[._]|$)",
        lambda m: m[1],
        lambda m: m[2] + "." + m[3],
    ),
    # SMAP level 4: SMAP_L4_SM_gph_20261223T223000_Vv8013_001.h5
    (
        r"SMAP_L4_(SM_gph|SM_aup|SM_lmc|C_mdl)_\d{8}T\d{6}_V[bv](\d)\d{3}_\d{3}(?=[._]|$)",
        lambda m: {
            "SM_GPH": "SPL4SMGP",
            "SM_AUP": "SPL4SMAU",
            "SM_LMC": "SPL4SMLM",
            "C_MDL": "SPL4CMDL",
        }[m[1].upper()],
        lambda m: m[2],
    ),
    # SMAP level 3 has a release number, not the version: SMAP_L3_SM_P_20261224_R19240_001.h5
    (
        r"SMAP_L3_(SM|FT)_P(_E)?_\d{8}(?=[._]|$)",
        lambda m: "SPL3" + m[1] + "P" + (m[2] or ""),
        None,
    ),
    # ECOSTRESS: ECOv002_L2T_LSTE_47981_015_24MZV_20261221T143729_0713_01_LST.tif
    (
        r"ECOv(\d{3})_(L\d[A-Z]*_[A-Z]+(?:_ALEXI)?)_\d*[A-Z]*_.*\d{8}",
        lambda m: "ECO_" + m[2],
        lambda m: m[1],
    ),
    # ECOSTRESS version 1: ECOSTRESS_L2_LSTE_29782_005_20231007T070754_0601_01.h5
    (
        r"ECOSTRESS_(" + "|".join(sorted(ECOSTRESS_1_NAMES, reverse=True)) + r")_\d{5}_",
        lambda m: ECOSTRESS_1_NAMES[m[1].upper()],
        lambda m: "001",
    ),
    # EMIT: EMIT_L2A_RFL_001_20260831T012520_2624301_059.nc
    (
        r"EMIT_(L1B|L2A|L2B)_(RAD|OBS|ATT|RFL|RFLUNCERT|MASK|MIN|MINUNCERT|CH4ENH|CH4PLM|CO2ENH|CO2PLM|FRCOV)(?:QC)?_(\d{3})_\d{8}T\d{6}",
        emit_name,
        lambda m: m[3],
    ),
    # ASTER level 1T: AST_L1T_00411262026230350_20261226060052.hdf
    (
        r"(AST_L1T)_(\d{3})\d{14}_\d{14}(?=[._]|$)",
        lambda m: m[1],
        lambda m: m[2],
    ),
]
FILE_RULES = [(re.compile(rule, re.I), name, version) for rule, name, version in FILE_RULES]

# Files that come along with a data file and would be counted twice.
SIDE_FILES = (".xml", ".met", ".md5", ".sha256", ".json", ".jpg", ".jpeg", ".png", ".dmrpp")


def terra_and_aqua(*endings):
    """Return the MOD (Terra) and MYD (Aqua) names for these endings."""
    return tuple(start + ending for ending in endings for start in ("MOD", "MYD"))


MODIS_LEVEL_1 = terra_and_aqua("021KM", "02HKM", "02QKM", "03")
MODIS_ATMOSPHERE = terra_and_aqua(
    "04_L2", "05_L2", "06_L2", "07_L2", "35_L2", "08_D3", "08_E3", "08_M3"
)
PRE_6_NOTICE = (
    "https://www.earthdata.nasa.gov/data/alerts-outages/"
    "laads-daac-plan-decommission-pre-collection-6-modis-products"
)

# Versions that have left the catalog, so it can no longer answer for them.
# Add one only when a NASA page shows that it was withdrawn, and give that page.
# A page of None means the dataset's own page, which the report links anyway.
RETIRED = [
    {
        "names": tuple(IMERG_NAMES.values()),
        "versions": ("03", "04", "05", "06"),
        "reason": "NASA says that Version 07 supersedes the older versions of this "
        "dataset, which will no longer be available.",
        "page": None,
    },
    {
        "names": ("VNP46A1", "VNP46A2", "VNP46A3", "VNP46A4"),
        "versions": ("001",),
        "reason": "NASA said that version 1 would stay in its archive until "
        "30 September 2025. It is no longer in the catalog.",
        "page": "https://www.earthdata.nasa.gov/data/alerts-outages/production-snpp-viirs-v1.0-black-marble-products-stop-after-january-31-2025",
    },
    {
        "names": ("MCD12Q1", "MCD12C1"),
        "versions": ("051",),
        "reason": "NASA announced that version 5.1 would be decommissioned on "
        "7 January 2019. It is no longer in the catalog.",
        "page": "https://www.earthdata.nasa.gov/data/alerts-outages/modis-version-5-1-land-cover-type-data-products-decommissioned",
    },
    {
        "names": terra_and_aqua(
            "09A1", "09GA", "09GQ", "09Q1", "09CMG",
            "11A1", "11A2", "11B1", "11C1", "11C2", "11C3", "11_L2",
            "13A1", "13A2", "13A3", "13C1", "13C2", "13Q1",
            "14", "14A1", "14A2",
        )
        + ("MCD12C1", "MCD12Q1", "MCD12Q2")
        + ("MCD43A1", "MCD43A2", "MCD43A3", "MCD43A4")
        + ("MCD43C1", "MCD43C2", "MCD43C3", "MCD43C4"),
        "versions": ("005",),
        "reason": "The archive that held it says that MODIS Version 5 data have been "
        "decommissioned.",
        "page": "https://lpdaac.usgs.gov/news/modis-v005-replaces-v004/",
    },
    {
        "names": MODIS_LEVEL_1 + terra_and_aqua("09"),
        "versions": ("005",),
        "reason": "NASA said that this version would be decommissioned on 31 December "
        "2017, with no access to it afterwards.",
        "page": PRE_6_NOTICE,
    },
    {
        "names": MODIS_ATMOSPHERE,
        "versions": ("051",),
        "reason": "NASA said that this version would be decommissioned on 31 July 2017, "
        "with no access to it afterwards.",
        "page": PRE_6_NOTICE,
    },
    {
        "names": MODIS_ATMOSPHERE,
        "versions": ("005",),
        "reason": "NASA archive staff say that MODIS Collection 5 has been decommissioned "
        "and deleted.",
        "page": "https://forum.earthdata.nasa.gov/viewtopic.php?p=17889",
    },
    {
        "names": MODIS_LEVEL_1 + MODIS_ATMOSPHERE,
        "versions": ("005NRT", "051NRT"),
        "reason": "NASA stopped making near-real-time Collection 5 on 31 March 2017 and "
        "planned to shut down its servers soon after.",
        "page": "https://www.earthdata.nasa.gov/data/alerts-outages/lance-modis-c5-nrt1-nrt2-production-terminated-data-available-until-2017-04-08",
    },
    {
        "names": MODIS_LEVEL_1 + terra_and_aqua("09"),
        "versions": ("006",),
        "reason": "NASA planned to decommission and delete this version on 19 July 2023, "
        "and marks that notice as resolved.",
        "page": "https://www.earthdata.nasa.gov/data/alerts-outages/decommissioning-deletion-terra-aqua-modis-c6.0-level-1-land-collections-from",
    },
    # No notice found for these. The archive that holds these datasets lists every
    # version it offers, and these were not there on 26 December 2026.
    {
        "names": MODIS_LEVEL_1 + MODIS_ATMOSPHERE,
        "versions": ("002", "003", "004"),
        "reason": "NASA's archive for this dataset does not list this version "
        "(checked 26 December 2026).",
        "page": "https://ladsweb.modaps.eosdis.nasa.gov/archive/allData/",
    },
    {
        "names": MODIS_ATMOSPHERE,
        "versions": ("006",),
        "reason": "NASA's archive for this dataset does not list it under version 6.0 "
        "(checked 26 December 2026).",
        "page": "https://ladsweb.modaps.eosdis.nasa.gov/archive/allData/6/",
    },
]


class CatalogError(Exception):
    """NASA's catalog could not be reached or gave an unusable answer."""


# --- Reading the list -------------------------------------------------------


def parse_list(lines):
    """Return (name, version) pairs from "name,version" or "name version" lines.

    Blank lines, # comments and a "short_name,version" header are skipped.
    The version is "" when a line has only a name.
    """
    entries = []
    for line in lines:
        line = line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        if "," in line:
            fields = [f.strip() for f in next(csv.reader([line], skipinitialspace=True))]
        else:
            fields = line.rsplit(None, 1)
        name = fields[0]
        version = fields[1] if len(fields) > 1 else ""
        if name.lower() in ("short_name", "shortname", "name", "dataset") and (
            version.lower() == "version"
        ):
            continue
        if name:
            entries.append((name, version))
    return entries


# --- Reading a folder -------------------------------------------------------


def recognise(filename):
    """Return (short name, version) for a file name, or None.

    The version is "" for products whose file names do not show it.
    """
    for rule, name, version in FILE_RULES:
        match = rule.match(filename)
        if match:
            return name(match).upper(), version(match).upper() if version else ""
    return None


def scan_folder(folder):
    """Count the files of each dataset version in a folder and its subfolders.

    Returns ({(name, version): count}, [names that were not recognised]).
    """

    def stop(error):
        raise error

    counts, unknown = {}, []
    for _, subfolders, files in os.walk(folder, onerror=stop):
        subfolders.sort()
        for filename in sorted(files):
            if filename.startswith(".") or filename.lower().endswith(SIDE_FILES):
                continue
            found = recognise(filename)
            if found:
                counts[found] = counts.get(found, 0) + 1
            else:
                unknown.append(filename)
    return counts, unknown


# --- Comparing versions -----------------------------------------------------


def version_key(version, name=""):
    """Split a version into its letters and its numbers.

    Two versions can be put in order only if their letters match, so "RL06v03"
    and "RL06v04" compare, while "6.1" and "6.1NRT" do not.
    Returns None if the version has no number.
    """
    text = re.sub(r"\s+", "", version).lower()
    text = re.sub(r"^(version|ver|v)\.?(?=\d)", "", text)
    if POINTLESS_NAME.match(name):
        text = re.sub(
            r"^\d+(?=$|nrt$)",
            lambda m: POINTLESS_VERSION.sub(r"\1.\2", m.group())
            if POINTLESS_VERSION.fullmatch(m.group())
            else m.group(),
            text,
        )
    numbers = []
    for run in re.findall(r"\d+(?:[.\-_]\d+)*", text):
        parts = [int(p) for p in re.split(r"[.\-_]", run)]
        while len(parts) > 1 and parts[-1] == 0:
            parts.pop()
        numbers.append(tuple(parts))
    if not numbers:
        return None
    letters = tuple(re.split(r"\d+(?:[.\-_]\d+)*", text))
    return letters, tuple(numbers)


def is_near_real_time(version):
    return "nrt" in version.lower() or "near-real-time" in version.lower()


# --- Talking to the catalog -------------------------------------------------


def fetch_json(path, params, attempts=3):
    url = CMR + path + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url, headers={"User-Agent": "datastale/" + __version__}
    )
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            problem = "HTTP {}".format(error.code)
            if error.code < 500 and error.code != 429:
                break
        except (OSError, ValueError) as error:
            problem = str(getattr(error, "reason", error))
        if attempt + 1 < attempts:
            time.sleep(2**attempt)
    raise CatalogError("NASA's catalog did not answer properly ({})".format(problem))


def clean(text):
    """Collapse whitespace and drop control characters from catalog text."""
    return "".join(c for c in " ".join((text or "").split()) if c.isprintable())


def find_link(umm):
    doi = clean((umm.get("DOI") or {}).get("DOI"))
    if doi:
        return doi if doi.startswith("http") else "https://doi.org/" + doi
    for related in umm.get("RelatedUrls") or []:
        if related.get("Type") == "DATA SET LANDING PAGE":
            return clean(related.get("URL"))
    return ""


def find_notice(abstract):
    """Return the opening sentences in which NASA says a version was replaced."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", clean(abstract))
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)[:4]
    words = r"decommission|supersed|retired|replaced by|no longer (be )?available|encouraged to use|advised to use"
    return " ".join(s for s in sentences if re.search(words, s, re.I))


def look_up(name, fetch=fetch_json):
    """Return one record per version that the catalog lists for a dataset."""
    params = {
        "short_name": name,
        "page_size": 2000,
        # Without this, CMR silently leaves out versions marked as deprecated.
        "include_non_operational": "true",
    }
    try:
        details = fetch("collections.umm_json", params)["items"]
        listing = fetch(
            "collections.json", dict(params, include_granule_counts="true")
        )["feed"]["entry"]
        files = {entry["id"]: entry.get("granule_count") for entry in listing}

        versions = {}
        for item in details:
            umm = item["umm"]
            if umm["ShortName"].strip().lower() != name.lower():
                continue
            record = {
                "name": umm["ShortName"],
                "version": clean(str(umm["Version"])),
                "progress": umm.get("CollectionProgress") or "",
                "files": files.get(item["meta"]["concept-id"]),
                "changes": clean(umm.get("VersionDescription")),
                "notice": find_notice(umm.get("Abstract")),
                "link": find_link(umm),
            }
            # Two archives can list the same version. Keep the one still in use.
            rank = (record["progress"] != "DEPRECATED", record["files"] or 0)
            kept = versions.get(record["version"])
            if kept is None or rank > kept[0]:
                versions[record["version"]] = (rank, record)
    except (KeyError, TypeError, AttributeError) as error:
        raise CatalogError("NASA's catalog sent an unexpected answer") from error
    return [record for _, record in versions.values()]


# --- Deciding ---------------------------------------------------------------


def find_retired(name, version):
    """Return the RETIRED entry for a dataset version, or None."""
    wanted = version_key(version, name)
    for entry in RETIRED:
        if name.upper() in entry["names"] and any(
            wanted == version_key(v, name) for v in entry["versions"]
        ):
            return entry
    return None


def find_highest(records, name, letters=None):
    """Return the highest of these versions if they can all be put in order."""
    keyed = [(version_key(r["version"], name), r) for r in records]
    kinds = {key[0] if key else None for key, _ in keyed}
    if len(kinds) != 1 or None in kinds or (letters and kinds != {letters}):
        return None
    return max(keyed, key=lambda pair: pair[0][1])[1]


def judge(name, version, records):
    """Compare one dataset and version with what the catalog lists."""
    result = {
        "name": name,
        "version": version,
        "status": UNKNOWN,
        "newest_version": None,
        "notes": [],
        "what_changed": "",
        "link": "",
    }
    notes = result["notes"]

    if not records:
        notes.append("NASA's catalog lists no dataset with this short name.")
        return result

    def key(record):
        return version_key(record["version"], name)

    available = [
        r for r in records if r["progress"] not in NOT_READY | {"DEPRECATED"}
    ]
    listed = ", ".join(sorted(r["version"] for r in available)) or "none"

    if not version:
        notes.append("No version was given. Versions offered: {}.".format(listed))
        newest = find_highest(
            [r for r in available if not is_near_real_time(r["version"])], name
        )
        if newest:
            result["newest_version"] = newest["version"]
            result["link"] = newest["link"]
        return result

    wanted = version_key(version, name)
    mine = next(
        (r for r in records if r["version"].lower() == version.lower()), None
    ) or next((r for r in records if wanted and key(r) == wanted), None)
    if mine is None:
        entry = find_retired(name, version)
        if entry:
            result["status"] = GONE
            notes.append(entry["reason"])
            if entry["page"]:
                notes.append("Source: " + entry["page"])
        else:
            notes.append(
                "Version {} is not in NASA's catalog, so it may have been removed or "
                "mistyped. Versions offered: {}.".format(version, listed)
            )
        same_kind = [
            r for r in available if is_near_real_time(r["version"]) == is_near_real_time(version)
        ]
        newest = find_highest(same_kind, name, wanted and wanted[0])
        if newest:
            result["newest_version"] = newest["version"]
            result["link"] = newest["link"]
            if entry:
                result["what_changed"] = newest["changes"]
        return result

    wanted = key(mine)
    others = [
        r
        for r in available
        if r is not mine
        and is_near_real_time(r["version"]) == is_near_real_time(mine["version"])
    ]
    comparable = [r for r in others if wanted and key(r) and key(r)[0] == wanted[0]]
    unordered = [r for r in others if r not in comparable]
    higher = sorted((r for r in comparable if key(r)[1] > wanted[1]), key=lambda r: key(r)[1])
    # A higher version with no files may be a placeholder, unless this
    # dataset's files are not counted in the catalog at all.
    ready = [r for r in higher if r["files"] or not mine["files"]]
    with_files = [r for r in ready if r["files"]]
    newest = (with_files or ready or [None])[-1]

    retired = mine["progress"] == "DEPRECATED"
    replaced = retired or mine["progress"] == "SUPERSEDED"
    if mine["notice"] and replaced:
        notes.append("NASA says: " + mine["notice"])

    if retired and not mine["files"]:
        result["status"] = GONE
        notes.append("NASA marks this version as deprecated and lists no files for it.")
    elif newest:
        result["status"] = NEWER
        if replaced:
            notes.append("NASA marks this version as {}.".format(mine["progress"].lower()))
    elif replaced:
        notes.append(
            "NASA marks this version as {}, but no higher version was found.".format(
                mine["progress"].lower()
            )
        )
    elif mine["progress"] in NOT_READY:
        notes.append("NASA lists this version as not released yet.")
    elif higher:
        notes.append(
            "Version {} is listed but has no files yet.".format(higher[-1]["version"])
        )
    elif unordered:
        notes.append(
            "NASA also lists versions that cannot be put in order with yours: "
            "{}.".format(", ".join(sorted(r["version"] for r in unordered)))
        )
    else:
        result["status"] = CURRENT
        if not mine["files"]:
            notes.append("The catalog lists no files for it, so check that you can still get it.")

    if newest:
        result["newest_version"] = newest["version"]
        result["what_changed"] = newest["changes"]
        result["link"] = newest["link"]
        if not replaced:
            notes.append(CAUTION)
    else:
        result["link"] = mine["link"]
        if result["status"] == CURRENT:
            result["newest_version"] = mine["version"]
    return result


def check(entries, fetch=fetch_json):
    """Check (name, version) pairs. Each dataset is looked up once."""
    found = {}
    results = []
    for name, version in entries:
        if name.lower() not in found:
            try:
                found[name.lower()] = look_up(name, fetch)
            except CatalogError as error:
                found[name.lower()] = error
        records = found[name.lower()]
        if isinstance(records, CatalogError):
            result = judge(name, version, [])
            result["notes"] = [str(records) + "."]
            result["lookup_failed"] = True
        else:
            result = judge(name, version, records)
            result["lookup_failed"] = False
        results.append(result)
    return results


# --- Reporting --------------------------------------------------------------


def shorten(text, limit=300):
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def as_table(results):
    rows = [("DATASET", "YOURS", "NEWEST", "RESULT")] + [
        (r["name"], r["version"] or "?", r["newest_version"] or "-", r["status"])
        for r in results
    ]
    if any("files" in r for r in results):
        counts = ["FILES"] + [str(r["files"]) for r in results]
        rows = [row[:2] + (count,) + row[2:] for row, count in zip(rows, counts)]
    last = len(rows[0]) - 1
    widths = [max(len(row[i]) for row in rows) for i in range(last)]
    lines = [
        "  ".join([cell.ljust(w) for cell, w in zip(row, widths)] + [row[last]])
        for row in rows
    ]
    for r in results:
        if r["status"] == CURRENT and not r["notes"]:
            continue
        title = " ".join(part for part in (r["name"], r["version"]) if part)
        lines += ["", "{}: {}".format(title, r["status"])]
        lines += ["  " + shorten(note) for note in r["notes"]]
        if r["what_changed"]:
            lines.append(
                "  What changed in {}: {}".format(
                    r["newest_version"], shorten(r["what_changed"])
                )
            )
        if r["link"]:
            lines.append("  " + r["link"])
    return "\n".join(lines)


def as_json(results, unknown=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    report = {
        "tool": "datastale",
        "tool_version": __version__,
        "checked_at": now.isoformat(timespec="seconds"),
        "source": CMR,
        "results": results,
    }
    if unknown is not None:
        report["files_not_recognised"] = unknown
    return json.dumps(report, indent=2, ensure_ascii=False)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="datastale",
        description="Check whether NASA has published newer versions of your datasets.",
        epilog="Exit codes: 0 finished; 1 with --strict, something is newer or no "
        "longer offered; 2 a lookup failed or the input could not be read.",
    )
    parser.add_argument(
        "path",
        help='list with one "name,version" per line, a folder of downloaded files, '
        "or - to read a list from standard input",
    )
    parser.add_argument("--format", choices=("table", "json"), default="table")
    parser.add_argument(
        "--strict", action="store_true", help="exit with code 1 if anything needs attention"
    )
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    counts, unknown = None, None
    try:
        if args.path == "-":
            entries = parse_list(sys.stdin)
        elif os.path.isdir(args.path):
            counts, unknown = scan_folder(args.path)
            entries = sorted(counts)
        else:
            with open(args.path, encoding="utf-8") as handle:
                entries = parse_list(handle)
    except (OSError, ValueError, csv.Error) as error:
        print("datastale: cannot read {}: {}".format(args.path, error), file=sys.stderr)
        return 2
    if not entries:
        problem = "the list has no datasets in it"
        if counts is not None:
            problem = "no file names were recognised in this folder"
        print("datastale: " + problem, file=sys.stderr)
        return 2

    results = check(entries)
    if counts is not None:
        for entry, result in zip(entries, results):
            result["files"] = counts[entry]
            if not entry[1] and not result["lookup_failed"]:
                result["notes"] = [
                    note.replace("No version was given.", "These file names do not show the version.")
                    for note in result["notes"]
                ]
    if args.format == "json":
        print(as_json(results, unknown))
    else:
        print(as_table(results))
        if unknown:
            print("\nNot recognised: {} file(s), such as {}".format(
                len(unknown), clean(", ".join(unknown[:3]))))
    if any(r["lookup_failed"] for r in results):
        return 2
    if args.strict and any(r["status"] in (NEWER, GONE) for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

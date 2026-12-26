"""datastale: has NASA published a newer version of the datasets you use?

Give it a list of dataset short names and versions. It looks each one up in
NASA's public catalog (the Common Metadata Repository, or CMR) and reports
whether a higher-numbered version exists and whether yours is still offered.

It only reads. It sends dataset names to NASA and nothing else.
"""

import argparse
import csv
import datetime
import json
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
# SAGE III on the space station (names starting g3b) does the same: 5.3 is "53".
POINTLESS_NAME = re.compile(r"(MOD|MYD|MCD|MO\d|MY\d|g3b)", re.I)
POINTLESS_VERSION = re.compile(r"0?([4-9])([1-9])")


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
        return result

    wanted = version_key(version, name)
    mine = next(
        (r for r in records if r["version"].lower() == version.lower()), None
    ) or next((r for r in records if wanted and key(r) == wanted), None)
    if mine is None:
        notes.append(
            "The catalog does not list this version. It may have been removed, "
            "or the version may be mistyped. Versions offered: {}.".format(listed)
        )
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
        (r["name"], r["version"] or "-", r["newest_version"] or "-", r["status"])
        for r in results
    ]
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    lines = [
        "  ".join([cell.ljust(w) for cell, w in zip(row, widths)] + [row[3]])
        for row in rows
    ]
    for r in results:
        if r["status"] == CURRENT and not r["notes"]:
            continue
        lines += ["", "{} {}: {}".format(r["name"], r["version"], r["status"]).replace(" :", ":")]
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


def as_json(results):
    now = datetime.datetime.now(datetime.timezone.utc)
    report = {
        "tool": "datastale",
        "tool_version": __version__,
        "checked_at": now.isoformat(timespec="seconds"),
        "source": CMR,
        "results": results,
    }
    return json.dumps(report, indent=2, ensure_ascii=False)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="datastale",
        description="Check whether NASA has published newer versions of your datasets.",
        epilog="Exit codes: 0 finished; 1 with --strict, something is newer or no "
        "longer offered; 2 a lookup failed or the list could not be read.",
    )
    parser.add_argument("list", help='file with one "name,version" per line, or - for standard input')
    parser.add_argument("--format", choices=("table", "json"), default="table")
    parser.add_argument(
        "--strict", action="store_true", help="exit with code 1 if anything needs attention"
    )
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    try:
        if args.list == "-":
            entries = parse_list(sys.stdin)
        else:
            with open(args.list, encoding="utf-8") as handle:
                entries = parse_list(handle)
    except (OSError, ValueError, csv.Error) as error:
        print("datastale: cannot read the list: {}".format(error), file=sys.stderr)
        return 2
    if not entries:
        print("datastale: the list has no datasets in it", file=sys.stderr)
        return 2

    results = check(entries)
    print(as_json(results) if args.format == "json" else as_table(results))
    if any(r["lookup_failed"] for r in results):
        return 2
    if args.strict and any(r["status"] in (NEWER, GONE) for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

# datastale

Has NASA published a newer version of the data you use?

Give datastale a list of NASA dataset names and versions. It looks each one up
in NASA's public catalog and tells you whether a newer version exists, whether
yours is still offered, and what NASA says changed.

**This is an early draft.** It checks lists of dataset names. It does not yet
recognise downloaded files.

## Use it

You need Python 3.9 or later. There is nothing else to install, and you don't
need a NASA account.

Write a list with one dataset per line:

```
short_name,version
MOD13Q1,006
GEDI02_A,002
SPL3SMP,009
```

Then run:

```
python datastale.py mylist.csv
```

```
DATASET   YOURS  NEWEST  RESULT
MOD13Q1   006    061     no longer offered
GEDI02_A  002    003     newer version exists
SPL3SMP   009    009     current
```

Below the table, each dataset that needs attention gets NASA's description of
the changes and a link.

- `--format json` prints a machine-readable report.
- `--strict` exits with code 1 if anything is newer or no longer offered, which
  is useful in a scheduled job. Code 2 always means that a lookup failed or the
  list could not be read.

## What the results mean

| Result | Meaning |
| --- | --- |
| current | The catalog offers no higher version that can be compared with yours. |
| newer version exists | A higher-numbered version is offered. |
| no longer offered | NASA marks your version as deprecated and lists no files for it. |
| could not tell | The dataset or version is not in the catalog, the versions cannot be put in order, or the lookup failed. The report says which. |

**"Newer version exists" does not mean your data is wrong.** A higher number is
not always a replacement. GLDAS 2.0 and 2.1, for example, are separate products
that NASA keeps side by side. Read NASA's description before you switch.

## Limits

- NASA data only, and only what is in its Common Metadata Repository.
- It compares version numbers. It cannot see files that were replaced without a
  new version number.
- Near-real-time versions are compared only with each other.

## Privacy

datastale sends dataset names to `cmr.earthdata.nasa.gov` and nothing else. It
only reads your list and never changes your files.

## How this was made

The code, tests and text were written by an AI model (Claude, by Anthropic) at the
direction of the project's owner, who has not reviewed the code line by line.
**A scientist who uses NASA data is wanted as a co-maintainer.**

This project is not affiliated with or endorsed by NASA.

## Licence

MIT. See [LICENSE](LICENSE).

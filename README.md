# datastale

Has NASA published a newer version of the data you use?

Point datastale at a folder of downloaded NASA files, or give it a list of
dataset names and versions. It looks each dataset up in NASA's public catalog
and tells you whether a newer version exists, whether yours is still offered,
and what NASA says changed.

> **Early version, feedback wanted.** It has been tested on published NASA file
> names, but not yet by researchers on their own data. If it gets something
> wrong, misses your files, or isn't useful to you, please
> [open an issue](https://github.com/Nitin-Alex/datastale/issues). Check any
> report before you paste it, because it can include your own file names.

## Use it

You need Python 3.11 or later. There is nothing else to install, and you don't
need a NASA account.

### Set up

**1. Check your Python version.** Open a terminal (Terminal on a Mac or Linux,
Terminal or PowerShell on Windows) and run:

```
python --version
```

If that isn't found or shows a version below 3.11, try `python3 --version`, or
`py --version` on Windows. Use whichever one shows 3.11 or later in place of
`python` in every command below. If none does, install Python from
[python.org](https://www.python.org/downloads/), open a new terminal and check
again.

**2. Download datastale.**
[Download the ZIP file](https://github.com/Nitin-Alex/datastale/archive/refs/heads/main.zip)
and unpack it, which gives you a folder called `datastale-main`. Or, if you use
git, run this to get a folder called `datastale`:

```
git clone https://github.com/Nitin-Alex/datastale.git
```

**3. Go to that folder in the terminal.** Type `cd` and a space, drag the folder
onto the terminal window to fill in its location, and press Enter. It looks
something like this:

```
cd Downloads/datastale-main
```

Choose the folder that has `datastale.py` directly inside it. On Windows,
unpacking can put one `datastale-main` folder inside another, and you need the
inner one.

Run the commands below from there.

### Check a folder

```
python datastale.py path/to/my/data
```

It reads the file names in the folder and its subfolders, never the files
themselves. It recognises most files from these product families:

| Family | Example datasets |
| --- | --- |
| MODIS and VIIRS land, snow and atmosphere | MOD13Q1, MCD43A4, VNP46A2 |
| ICESat-2 | ATL03, ATL06, ATL08 |
| GEDI levels 1 and 2 | GEDI02_A |
| GPM IMERG precipitation | GPM_3IMERGDF, GPM_3IMERGHH |
| Harmonized Landsat Sentinel-2 | HLSL30, HLSS30 |
| GLDAS | GLDAS_NOAH025_3H |
| SMAP levels 3 and 4, radiometer and model products | SPL3SMP, SPL4SMGP |
| ECOSTRESS | ECO2LSTE, ECO_L2T_LSTE |
| EMIT levels 1 and 2 | EMITL2ARFL |
| ASTER level 1T | AST_L1T |

Files that it does not recognise are counted and listed as such. SMAP level 3
file names do not show the version, so for those it can only tell you which
versions are offered.

### Check a list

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
  input could not be read.

## What the results mean

| Result | Meaning |
| --- | --- |
| current | The catalog offers no higher version that can be compared with yours. |
| newer version exists | A higher-numbered version is offered. |
| no longer offered | NASA marks your version as deprecated and lists no files for it, or a NASA page shows that it was withdrawn. |
| could not tell | The dataset or version is not in the catalog, the versions cannot be put in order, or the lookup failed. The report says which. |

**"Newer version exists" does not mean your data is wrong.** A higher number is
not always a replacement. GLDAS 2.0 and 2.1, for example, are separate products
that NASA keeps side by side. Read NASA's description before you switch.

## Limits

- NASA data only, and only what is in its Common Metadata Repository.
- It compares version numbers. It cannot see files that were replaced without a
  new version number.
- Some old versions have left the catalog completely. datastale knows some of
  them from NASA's own pages (`RETIRED` in `datastale.py`). For the rest it says
  "could not tell" and lists the versions on offer.
- Near-real-time versions are compared only with each other.

## Privacy

datastale sends dataset names to `cmr.earthdata.nasa.gov` and nothing else. It
does not send your file names, and it never opens or changes your data files.

## How this was made

The code, tests and text were written by an AI model (Claude, by Anthropic) at the
direction of the project's owner, who has not reviewed the code line by line.
**A scientist who uses NASA data is wanted as a co-maintainer.**

This project is not affiliated with or endorsed by NASA.

## Licence

MIT. See [LICENSE](LICENSE).

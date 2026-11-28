#!/usr/bin/env python3
"""Build the datasets used by the "Python for Data Analysis" book track.

Sources (downloaded at build time, never committed):
  * wesm/pydata-book (2nd-edition branch): the book's companion example files,
    Bitly 1.USA.gov records, US baby names, USDA food database and the 2012 FEC
    contributions file.
  * GroupLens: MovieLens 1M (redistribution terms: fetched from the source).

Each dataset gets the same manifest as scripts/fetch_datasets.py, so the
catalogue, the notebook mount (/opt/opencs/datasets/<slug>/v1/...) and the
browser runtime (/datasets/<slug>/v1/...) all see identical files. Besides the
main file, a version folder may hold ``extra_files`` (listed in the manifest).

Browser-friendliness: MovieLens' "::"-separated files are also written as CSV
(the C parser is fast in WebAssembly); the 158 MB FEC file is reduced to a
deterministic 120k-row sample (US federal data, public domain).

Usage:
    python scripts/fetch_book_datasets.py [--force] [--only pydata-book,movielens-1m]
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import shutil
import sys
import zipfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_datasets import (  # noqa: E402
    MANIFESTS,
    RAW,
    SERVING,
    column_schema,
    download,
    preview_records,
    sha256_file,
)

BOOK = "https://raw.githubusercontent.com/wesm/pydata-book/2nd-edition/"
BOOK_REPO = "https://github.com/wesm/pydata-book/tree/2nd-edition"
EXAMPLES = [
    "array_ex.txt", "csv_mindex.csv", "ex1.csv", "ex1.xlsx", "ex2.csv", "ex3.csv", "ex3.txt",
    "ex4.csv", "ex5.csv", "ex6.csv", "ex7.csv", "example.json", "fdic_failed_bank_list.html",
    "macrodata.csv", "segismundo.txt", "spx.csv", "stinkbug.png", "stock_px.csv",
    "stock_px_2.csv", "test_file.csv", "tips.csv", "tseries.csv", "volume.csv",
]  # *.pkl files are deliberately excluded: unpickling runs arbitrary code.
FEC_SAMPLE_ROWS = 120_000


def _write_manifest(
    *,
    slug: str,
    title: str,
    category: str,
    summary: str,
    description: str,
    tags: list[str],
    position: int,
    license: str,
    license_url: str,
    license_status: str,
    source_url: str,
    attribution: str,
    notes: str,
    main: Path,
    frame: pd.DataFrame,
    extra_files: list[Path],
) -> None:
    version_dir = SERVING / slug / "v1"
    relative = f"{slug}/v1/{main.name}"
    checksum = sha256_file(main)
    size = main.stat().st_size
    extras = [
        {
            "path": str(path.relative_to(version_dir)),
            "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        }
        for path in sorted(extra_files)
    ]
    manifest = {
        "schema_version": 1,
        "dataset_id": slug,
        "slug": slug,
        "title": title,
        "category": category,
        "summary": summary,
        "description": description,
        "teaching_tags": tags,
        "position": position,
        "license": license,
        "license_url": license_url,
        "license_status": license_status,
        "source_url": source_url,
        "attribution": attribution,
        "notes": notes,
        "generated_at": dt.datetime.now(dt.UTC).isoformat(),
        "generator": "scripts/fetch_book_datasets.py",
        "versions": [
            {
                "version": 1,
                "format": "csv",
                "file": main.name,
                "object_key": relative,
                "relative_mount_path": relative,
                "sha256": checksum,
                "size_bytes": size,
                "row_count": int(len(frame)),
                "columns": column_schema(frame),
                "preview": preview_records(frame),
                "published_at": dt.datetime.now(dt.UTC).isoformat(),
                "transform": {"rows": int(len(frame)), "extra_files": len(extras)},
                "extra_files": extras,
            }
        ],
    }
    MANIFESTS.mkdir(parents=True, exist_ok=True)
    (MANIFESTS / f"{slug}.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    (version_dir / "manifest.json").write_text(
        json.dumps(
            {
                "dataset_id": slug,
                "version": 1,
                "title": title,
                "file": main.name,
                "sha256": checksum,
                "size_bytes": size,
                "row_count": int(len(frame)),
                "license": license,
                "source_url": source_url,
                "extra_files": [e["path"] for e in extras],
            },
            indent=2,
        )
        + "\n"
    )
    total = size + sum(e["size_bytes"] for e in extras)
    print(f"[{slug}] {relative} + {len(extras)} files ({total / 1e6:.1f} MB)")


def _fresh(slug: str) -> Path:
    version_dir = SERVING / slug / "v1"
    if version_dir.exists():
        shutil.rmtree(version_dir)
    version_dir.mkdir(parents=True)
    return version_dir


def build_pydata_book() -> None:
    out = _fresh("pydata-book")
    for name in EXAMPLES:
        source = download(BOOK + "examples/" + name, RAW / "pydata-book" / "examples" / name)
        shutil.copyfile(source, out / name)
    main = out / "macrodata.csv"
    frame = pd.read_csv(main)
    _write_manifest(
        slug="pydata-book",
        title="Python for Data Analysis — companion files",
        category="Book",
        summary="The small example files used throughout the book (ex1.csv…ex7.csv, macrodata, stock prices, tips, JSON and HTML samples).",
        description=(
            "Companion example files for Python for Data Analysis, 2nd edition (Wes McKinney). "
            "Used by the book track for reading text formats, missing data, reshaping, time series "
            "and plotting. The main file is the US macroeconomic dataset (statsmodels)."
        ),
        tags=["book", "file-formats", "time-series", "reshaping"],
        position=200,
        license="Companion files distributed with the book's repository (no explicit licence file)",
        license_url=BOOK_REPO,
        license_status="review-required",
        source_url=BOOK_REPO + "/examples",
        attribution="Wes McKinney, Python for Data Analysis (O'Reilly), companion repository.",
        notes="Pickle files from the repository are excluded on purpose.",
        main=main,
        frame=frame,
        extra_files=[p for p in out.iterdir() if p.name != main.name],
    )


def build_bitly() -> None:
    out = _fresh("bitly-usagov")
    source = download(BOOK + "datasets/bitly_usagov/example.txt", RAW / "pydata-book" / "bitly" / "example.txt")
    shutil.copyfile(source, out / "example.txt")
    records = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
    frame = pd.DataFrame(records)[["tz", "a", "c", "nk", "u", "r", "t", "hh", "cy"]].rename(
        columns={"a": "agent", "c": "country", "nk": "known_user", "u": "url", "r": "referrer", "t": "timestamp", "hh": "host", "cy": "city"}
    )
    main = out / "records.csv"
    frame.to_csv(main, index=False)
    _write_manifest(
        slug="bitly-usagov",
        title="1.USA.gov clicks via Bitly (2011)",
        category="Book",
        summary="3,560 anonymised click records shortened through bit.ly for .gov URLs; JSON lines plus a flattened CSV.",
        description="Each record is one click on a bit.ly-shortened .gov/.mil link: time zone, browser agent, country, city. "
        "example.txt is the raw JSON-lines file the book parses; records.csv is a flattened convenience copy.",
        tags=["book", "json", "capstone", "value_counts"],
        position=210,
        license="US Government open data feed (1.USA.gov), redistributed in the book repository",
        license_url=BOOK_REPO,
        license_status="review-required",
        source_url=BOOK_REPO + "/datasets/bitly_usagov",
        attribution="USA.gov / Bitly via Python for Data Analysis companion repository.",
        notes="",
        main=main,
        frame=frame,
        extra_files=[out / "example.txt"],
    )


def build_movielens() -> None:
    out = _fresh("movielens-1m")
    archive = download("https://files.grouplens.org/datasets/movielens/ml-1m.zip", RAW / "movielens" / "ml-1m.zip")
    with zipfile.ZipFile(archive) as zf:
        def table(name: str, columns: list[str]) -> pd.DataFrame:
            raw = zf.read(f"ml-1m/{name}").decode("latin-1")
            return pd.read_csv(io.StringIO(raw), sep="::", engine="python", names=columns)

        users = table("users.dat", ["user_id", "gender", "age", "occupation", "zip"])
        ratings = table("ratings.dat", ["user_id", "movie_id", "rating", "timestamp"])
        movies = table("movies.dat", ["movie_id", "title", "genres"])
        readme = zf.read("ml-1m/README")
    users.to_csv(out / "users.csv", index=False)
    movies.to_csv(out / "movies.csv", index=False)
    main = out / "ratings.csv"
    ratings.to_csv(main, index=False)
    (out / "README.txt").write_bytes(readme)
    _write_manifest(
        slug="movielens-1m",
        title="MovieLens 1M",
        category="Book",
        summary="1,000,209 ratings of 3,706 movies by 6,040 users (GroupLens), as ratings.csv, users.csv and movies.csv.",
        description="The GroupLens MovieLens 1M dataset used in the book's chapter 14 example: merge ratings with "
        "users and movies, then pivot mean ratings by gender. Converted from '::'-separated .dat files to CSV.",
        tags=["book", "merge", "pivot_table", "capstone"],
        position=220,
        license="GroupLens research licence (non-commercial; no redistribution) — fetched from GroupLens at build time",
        license_url="https://files.grouplens.org/datasets/movielens/ml-1m-README.txt",
        license_status="restricted",
        source_url="https://grouplens.org/datasets/movielens/1m/",
        attribution="F. Maxwell Harper and Joseph A. Konstan. The MovieLens Datasets: History and Context. ACM TiiS 5(4), 2015.",
        notes="Downloaded from GroupLens at build time, not stored in the repository. README.txt carries the terms.",
        main=main,
        frame=ratings,
        extra_files=[out / "users.csv", out / "movies.csv", out / "README.txt"],
    )


def build_babynames() -> None:
    out = _fresh("us-baby-names")
    frames = []
    yob_dir = out / "yob"
    yob_dir.mkdir()
    for year in range(1880, 2011):
        source = download(BOOK + f"datasets/babynames/yob{year}.txt", RAW / "pydata-book" / "babynames" / f"yob{year}.txt")
        if year % 10 == 0:  # a few raw files to practise the read-and-concat pattern
            shutil.copyfile(source, yob_dir / f"yob{year}.txt")
        frame = pd.read_csv(source, names=["name", "sex", "births"])
        frame["year"] = year
        frames.append(frame)
    names = pd.concat(frames, ignore_index=True)
    main = out / "babynames.csv"
    names.to_csv(main, index=False)
    _write_manifest(
        slug="us-baby-names",
        title="US baby names 1880–2010",
        category="Book",
        summary="Every name given to at least five US babies per year, 1880–2010 (SSA): 1.69M rows of name, sex, births, year.",
        description="Social Security Administration name frequencies as used in the book's chapter 14. babynames.csv "
        "combines all years; yob/ holds one raw file per decade for practising the read-and-concat pattern.",
        tags=["book", "groupby", "pivot_table", "capstone"],
        position=230,
        license="US Government work (Social Security Administration), public domain",
        license_url="https://www.ssa.gov/oact/babynames/limits.html",
        license_status="public-domain",
        source_url=BOOK_REPO + "/datasets/babynames",
        attribution="US Social Security Administration via Python for Data Analysis companion repository.",
        notes="",
        main=main,
        frame=names,
        extra_files=list(yob_dir.iterdir()),
    )


def build_usda() -> None:
    out = _fresh("usda-food")
    source = download(BOOK + "datasets/usda_food/database.json", RAW / "pydata-book" / "usda" / "database.json")
    shutil.copyfile(source, out / "database.json")
    db = json.loads(source.read_text())
    info = pd.DataFrame(db, columns=["description", "group", "id", "manufacturer"])
    main = out / "foods.csv"
    info.to_csv(main, index=False)
    _write_manifest(
        slug="usda-food",
        title="USDA food nutrient database (subset)",
        category="Book",
        summary="6,636 foods with nutrient measurements (USDA); the raw nested JSON plus a flat foods.csv.",
        description="The book's chapter 14 USDA example: database.json holds one record per food with a nested list "
        "of nutrients; foods.csv is the flattened food-level table (description, group, id, manufacturer).",
        tags=["book", "json", "nested-data", "capstone"],
        position=240,
        license="US Government work (USDA), public domain",
        license_url="https://www.usda.gov/policies-and-links",
        license_status="public-domain",
        source_url=BOOK_REPO + "/datasets/usda_food",
        attribution="US Department of Agriculture via Python for Data Analysis companion repository.",
        notes="database.json is 32 MB: in the browser, loading it takes several seconds.",
        main=main,
        frame=info,
        extra_files=[out / "database.json"],
    )


def build_fec() -> None:
    out = _fresh("fec-2012")
    source = download(BOOK + "datasets/fec/P00000001-ALL.csv", RAW / "pydata-book" / "fec" / "P00000001-ALL.csv")
    full = pd.read_csv(source, low_memory=False)
    sample = full.sample(n=FEC_SAMPLE_ROWS, random_state=12).sort_index()
    main = out / "fec_2012_sample.csv"
    sample.to_csv(main, index=False)
    _write_manifest(
        slug="fec-2012",
        title="2012 US presidential campaign contributions (sample)",
        category="Book",
        summary=f"A deterministic {FEC_SAMPLE_ROWS:,}-row sample of the 1.0M contributions to 2012 presidential campaigns (FEC).",
        description="Federal Election Commission contribution records (candidate, contributor occupation, employer, "
        "state, amount, date) from the book's chapter 14, sampled with a fixed seed so results are reproducible.",
        tags=["book", "groupby", "binning", "capstone"],
        position=250,
        license="US Government work (Federal Election Commission), public domain",
        license_url="https://www.fec.gov/updates/sale-or-use-contributor-information/",
        license_status="public-domain",
        source_url=BOOK_REPO + "/datasets/fec",
        attribution="Federal Election Commission via Python for Data Analysis companion repository.",
        notes=f"Sample of {FEC_SAMPLE_ROWS:,} of {len(full):,} rows (random_state=12). FEC rules forbid using contributor names for solicitation.",
        main=main,
        frame=sample,
        extra_files=[],
    )


BUILDERS = {
    "pydata-book": build_pydata_book,
    "bitly-usagov": build_bitly,
    "movielens-1m": build_movielens,
    "us-baby-names": build_babynames,
    "usda-food": build_usda,
    "fec-2012": build_fec,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    chosen = [s.strip() for s in args.only.split(",") if s.strip()] or list(BUILDERS)
    failures = 0
    for slug in chosen:
        if slug not in BUILDERS:
            print(f"unknown dataset {slug}", file=sys.stderr)
            return 2
        if not args.force and (SERVING / slug / "v1" / "manifest.json").exists():
            print(f"[{slug}] present (use --force to rebuild)")
            continue
        try:
            BUILDERS[slug]()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"[{slug}] FAILED: {exc}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

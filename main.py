"""Build the ENEM 2015 data warehouse with Python's built-in SQLite support.

The raw semicolon-separated ENEM CSV is streamed into a temporary SQLite table;
SQLite performs the code mappings, aggregations and 64 grouping levels. The
persistent output is data/dw/enem.sqlite. CSV exports are optional.
"""
from __future__ import annotations

import argparse
import csv
import itertools
import math
import sqlite3
from pathlib import Path

SENT = "?"
SENT_INT = -1
PK = [
    "municipio_aplicacao", "raca", "classe_renda_familiar",
    "faixa_etaria", "estado_civil", "genero",
]
MEASURES = {
    "nota_cn": "NU_NOTA_CN", "nota_ch": "NU_NOTA_CH",
    "nota_lc": "NU_NOTA_LC", "nota_mt": "NU_NOTA_MT",
    "nota_comp1": "NU_NOTA_COMP1", "nota_comp2": "NU_NOTA_COMP2",
    "nota_comp3": "NU_NOTA_COMP3", "nota_comp4": "NU_NOTA_COMP4",
    "nota_comp5": "NU_NOTA_COMP5", "nota_redacao": "NU_NOTA_REDACAO",
}
RACA = {0: "nao declarada", 1: "branca", 2: "preta", 3: "parda", 4: "amarela", 5: "indigena", 6: "nao declarada"}
FAIXA = {**{c: "entre 10 e 20" for c in range(1, 6)}, **{c: "entre 21 e 30" for c in range(6, 12)}, **{c: "entre 31 e 40" for c in (12, 13)}, **{c: "entre 41 e 50" for c in (14, 15)}, **{c: "mais de 50" for c in range(16, 21)}}
ESTADO_CIVIL = {0: "solteiro", 1: "casado", 2: "divorciado", 3: "viuvo"}
B, MB, M, MA, A = "classe baixa", "classe media-baixa", "classe media", "classe media-alta", "classe alta"
INCOME = {**{c: B for c in "ABCD"}, **{c: MB for c in "EFG"}, **{c: M for c in "HIJKLM"}, **{c: MA for c in "NOP"}, "Q": A}
INCOME_COL = "Q006"
ENCODING = "latin-1"
DEFAULT_INPUT = Path("./data/csv/MICRODADOS_ENEM_2015.csv")
DEFAULT_OUT_DIR = Path("./data/dw")
DEFAULT_DATABASE = DEFAULT_OUT_DIR / "enem.sqlite"
DEFAULT_LEGACY_CSV = DEFAULT_OUT_DIR / "fato_media_grupo_cidade.csv"
RAW_COLUMNS = ["CO_MUNICIPIO_PROVA", "NO_MUNICIPIO_PROVA", "TP_COR_RACA", "TP_FAIXA_ETARIA", "TP_ESTADO_CIVIL", "TP_SEXO", INCOME_COL, *MEASURES.values()]
BATCH_SIZE = 25_000


def try_float(value):
    if value is None:
        return None
    try:
        result = float(str(value).strip().replace(",", "."))
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def try_int(value):
    number = try_float(value)
    return int(number) if number is not None else None


def qid(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_header(path: Path) -> dict[str, str]:
    with path.open("r", encoding=ENCODING, newline="") as f:
        try:
            header = next(csv.reader(f, delimiter=";"))
        except StopIteration as exc:
            raise ValueError(f"Input CSV is empty: {path}") from exc
    result = {name.strip().upper(): name for name in header}
    missing = [name for name in RAW_COLUMNS if name not in result]
    if missing:
        raise ValueError(f"Missing required columns: {missing}")
    return result


def create_raw_temp_table(con: sqlite3.Connection) -> None:
    columns = [f"{qid(c)} TEXT" for c in RAW_COLUMNS]
    con.execute("CREATE TEMP TABLE raw_enem (" + ", ".join(columns) + ")")


def import_csv_to_temp(con: sqlite3.Connection, path: Path, headers: dict[str, str]) -> int:
    create_raw_temp_table(con)
    placeholders = ",".join("?" for _ in RAW_COLUMNS)
    insert_sql = f"INSERT INTO raw_enem VALUES ({placeholders})"
    count = 0
    with path.open("r", encoding=ENCODING, newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        batch = []
        for row in reader:
            batch.append(tuple((row.get(headers[c]) or "").strip() or None for c in RAW_COLUMNS))
            if len(batch) >= BATCH_SIZE:
                con.executemany(insert_sql, batch)
                count += len(batch)
                batch.clear()
                print(f"  {count:,} raw rows loaded", end="\r", flush=True)
        if batch:
            con.executemany(insert_sql, batch)
            count += len(batch)
    print(f"  {count:,} raw rows loaded")
    return count


def mapping_case(column: str, mapping: dict[int, str], missing: str | None = None) -> str:
    cases = " ".join(f"WHEN {code} THEN '{label}'" for code, label in mapping.items())
    expr = f"CASE try_int({qid(column)}) {cases} ELSE '{SENT}' END"
    if missing is not None:
        expr = f"CASE WHEN {qid(column)} IS NULL THEN '{missing}' ELSE ({expr}) END"
    return expr


def build_transformed_temp(con: sqlite3.Connection) -> None:
    expressions = [
        "COALESCE(try_int(\"CO_MUNICIPIO_PROVA\"), -1) AS municipio_aplicacao",
        mapping_case("TP_COR_RACA", RACA, "nao declarada") + " AS raca",
        "CASE UPPER(\"Q006\") " + " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in INCOME.items()) + f" ELSE '{SENT}' END AS classe_renda_familiar",
        mapping_case("TP_FAIXA_ETARIA", FAIXA) + " AS faixa_etaria",
        mapping_case("TP_ESTADO_CIVIL", ESTADO_CIVIL, "nao informado") + " AS estado_civil",
        f"CASE UPPER(\"TP_SEXO\") WHEN 'M' THEN 'masculino' WHEN 'F' THEN 'feminino' ELSE '{SENT}' END AS genero",
        "NULLIF(TRIM(\"NO_MUNICIPIO_PROVA\"), '') AS municipio_nome",
    ]
    expressions += [f"try_float({qid(col)}) AS v_{name}" for name, col in MEASURES.items()]
    con.execute("CREATE TEMP TABLE transformed AS SELECT " + ",\n".join(expressions) + " FROM raw_enem")


def build_base(con: sqlite3.Connection) -> None:
    cols = list(PK)
    for name in MEASURES:
        cols += [f"COALESCE(SUM(v_{name}), 0.0) AS s_{name}", f"COUNT(v_{name}) AS n_{name}"]
    con.execute("CREATE TEMP TABLE base AS SELECT " + ", ".join(cols) + " FROM transformed GROUP BY " + ", ".join(PK))


def build_cube(con: sqlite3.Connection) -> int:
    con.execute("DROP TABLE IF EXISTS fato_media_grupo_cidade")
    definitions = [f"{d} INTEGER" if d == "municipio_aplicacao" else f"{d} TEXT" for d in PK]
    definitions += [f"media_{m} REAL" for m in MEASURES]
    con.execute("CREATE TABLE fato_media_grupo_cidade (" + ", ".join(definitions) + ")")
    inserts = []
    for size in range(len(PK) + 1):
        for kept_tuple in itertools.combinations(PK, size):
            kept = list(kept_tuple)
            where = [f"{d} <> ?" for d in kept]
            params = [SENT_INT if d == "municipio_aplicacao" else SENT for d in kept]
            select_dims = [d if d in kept else "NULL AS " + d for d in PK]
            aggregates = []
            for m in MEASURES:
                aggregates += [f"SUM(s_{m}) AS s_{m}", f"SUM(n_{m}) AS n_{m}"]
            group = " GROUP BY " + ", ".join(kept) if kept else ""
            having = " HAVING " + " + ".join(f"SUM(n_{m})" for m in MEASURES) + " > 0"
            source = "SELECT " + ", ".join(select_dims + aggregates) + " FROM base"
            if where:
                source += " WHERE " + " AND ".join(where)
            source += group + having
            outer = [*PK]
            outer += [f"CASE WHEN n_{m} > 0 THEN s_{m} / n_{m} END" for m in MEASURES]
            # Insert this grouping level; placeholders keep sentinel values safely bound.
            inserts.append(("INSERT INTO fato_media_grupo_cidade SELECT " + ", ".join(outer) + " FROM (" + source + ")", params))
    for sql, params in inserts:
        con.execute(sql, params)
    return con.execute("SELECT COUNT(*) FROM fato_media_grupo_cidade").fetchone()[0]


def build_dw(input_file: Path, database_file: Path):
    input_file = input_file.expanduser().resolve()
    database_file = database_file.expanduser().resolve()
    if not input_file.is_file():
        raise FileNotFoundError(f"Input CSV not found: {input_file}")
    database_file.parent.mkdir(parents=True, exist_ok=True)
    headers = read_header(input_file)
    con = sqlite3.connect(database_file)
    con.create_function("try_float", 1, try_float, deterministic=True)
    con.create_function("try_int", 1, try_int, deterministic=True)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("BEGIN")
        print(f"Input:  {input_file}\nOutput: {database_file}\nLoading selected CSV columns into a temporary SQLite table...")
        raw_count = import_csv_to_temp(con, input_file, headers)
        print("Mapping codes and creating city dimension...")
        build_transformed_temp(con)
        con.execute("DROP TABLE IF EXISTS dim_cidade")
        con.execute("CREATE TABLE dim_cidade AS SELECT municipio_aplicacao, MIN(municipio_nome) AS municipio_nome FROM transformed WHERE municipio_aplicacao <> -1 AND municipio_nome IS NOT NULL GROUP BY municipio_aplicacao ORDER BY municipio_aplicacao")
        print("Aggregating the full six-dimension grain...")
        build_base(con)
        print("Building all 64 grouping levels...")
        fact_count = build_cube(con)
        city_count = con.execute("SELECT COUNT(*) FROM dim_cidade").fetchone()[0]
        con.execute("DROP TABLE raw_enem")
        con.execute("DROP TABLE transformed")
        con.commit()
        print(f"Finished reading {raw_count:,} participants")
        return con, fact_count, city_count
    except Exception:
        con.rollback()
        con.close()
        raise


def check_uniqueness(con: sqlite3.Connection) -> int:
    sql = "SELECT COUNT(*) FROM (SELECT " + ",".join(PK) + " FROM fato_media_grupo_cidade GROUP BY " + ",".join(PK) + " HAVING COUNT(*) > 1)"
    return con.execute(sql).fetchone()[0]


def export_csv(con: sqlite3.Connection, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for table in ("dim_cidade", "fato_media_grupo_cidade"):
        destination = out_dir / f"{table}.csv"
        with destination.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            cur = con.execute(f"SELECT * FROM {table}")
            writer.writerow([x[0] for x in cur.description])
            while rows := cur.fetchmany(20_000):
                writer.writerows(rows)
        print(f"  exported {destination}")


def compare_with_legacy_csv(con: sqlite3.Connection, legacy_csv: Path) -> tuple[int, int]:
    legacy_csv = legacy_csv.resolve()
    headers = read_header(legacy_csv) if False else None  # legacy CSV uses UTF-8; handled below
    with legacy_csv.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        expected = [*PK, *(f"media_{m}" for m in MEASURES)]
        if not reader.fieldnames or any(c not in reader.fieldnames for c in expected):
            raise ValueError("Legacy CSV does not contain the expected fact-table columns")
        con.execute("DROP TABLE IF EXISTS temp.legacy_fact")
        con.execute("CREATE TEMP TABLE legacy_fact AS SELECT * FROM fato_media_grupo_cidade WHERE 0")
        placeholders = ",".join("?" for _ in expected)
        batch = []
        for row in reader:
            values = []
            for d in PK:
                value = (row.get(d) or "").strip()
                values.append(try_int(value) if d == "municipio_aplicacao" and value else (value or None))
            values += [try_float(row.get(f"media_{m}")) for m in MEASURES]
            batch.append(tuple(values))
            if len(batch) >= BATCH_SIZE:
                con.executemany(f"INSERT INTO legacy_fact VALUES ({placeholders})", batch)
                batch.clear()
        if batch:
            con.executemany(f"INSERT INTO legacy_fact VALUES ({placeholders})", batch)
    cols = ",".join(PK + [f"media_{m}" for m in MEASURES])
    a = f"SELECT {cols} FROM fato_media_grupo_cidade"
    b = f"SELECT {cols} FROM legacy_fact"
    new_only = con.execute(f"SELECT COUNT(*) FROM ({a} EXCEPT {b})").fetchone()[0]
    old_only = con.execute(f"SELECT COUNT(*) FROM ({b} EXCEPT {a})").fetchone()[0]
    return new_only, old_only


def parse_args():
    p = argparse.ArgumentParser(description="Build the ENEM DW directly with SQLite.")
    p.add_argument("--input", type=Path, default=DEFAULT_INPUT, help=f"Raw ENEM CSV (default: {DEFAULT_INPUT})")
    p.add_argument("--database", type=Path, default=DEFAULT_DATABASE, help=f"SQLite output file (default: {DEFAULT_DATABASE})")
    p.add_argument("--compare-csv", type=Path, default=None, help="Compare with an existing legacy fact CSV using EXCEPT.")
    p.add_argument("--no-auto-compare", action="store_true", help="Disable automatic comparison with the legacy CSV when present.")
    p.add_argument("--check-uniqueness", action="store_true", help="Check whether the six dimensions uniquely identify rows.")
    p.add_argument("--export-csv", action="store_true", help="Also export the two tables as semicolon-separated CSV files.")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    con, fact_count, city_count = build_dw(args.input, args.database)
    try:
        print(f"Done: {fact_count:,} fact rows and {city_count:,} cities stored in {args.database}")
        comparison = args.compare_csv
        if comparison is None and not args.no_auto_compare and DEFAULT_LEGACY_CSV.is_file():
            comparison = DEFAULT_LEGACY_CSV
        if comparison:
            print(f"Comparing against {comparison}...")
            new_only, old_only = compare_with_legacy_csv(con, comparison)
            print(f"  only in SQLite: {new_only:,}\n  only in legacy CSV: {old_only:,}")
            if new_only or old_only:
                print("WARNING: outputs differ; inspect before replacing the previous result.")
                return 2
            print("EXCEPT comparison passed in both directions.")
        if args.check_uniqueness:
            duplicates = check_uniqueness(con)
            if duplicates:
                print(f"WARNING: {duplicates:,} duplicate dimension keys found.")
                return 3
            print("Fact-key uniqueness check passed.")
        if args.export_csv:
            export_csv(con, args.database.resolve().parent)
        return 0
    finally:
        con.close()

if __name__ == "__main__":
    raise SystemExit(main())

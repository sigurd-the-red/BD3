#!/usr/bin/env python3
"""
ETL ENEM 2010-2015  ->  DIM_CIDADE + FATO MEDIA_GRUPO_CIDADE

Usage:
    python etl_enem.py --data-dir ./csv --out-dir ./dw
    (expects MICRODADOS_ENEM_2010.csv ... MICRODADOS_ENEM_2015.csv in --data-dir)

Stage 1  stream each CSV in chunks -> finest grain table with SUM and COUNT per grade.
Stage 2  every one of the 2^6 = 64 combinations of the PK is materialised
         (a PK column left NULL/empty = aggregate over that column).
         Averages are always SUM/COUNT of the *people*, never an average of averages.

Output : fato_media_grupo_cidade.csv  (';' separated, NULL = empty field)
         dim_cidade.csv
"""
import argparse
import itertools
import os
import sys

import pandas as pd

YEARS = range(2010, 2016)
SENT = "?"      # "value outside the allowed domain": counts only in aggregate rows
SENT_INT = -1   # same, for municipio

PK = ["ano", "municipio_aplicacao", "raca", "classe_renda_familiar",
      "faixa_etaria", "estado_civil"]

MEASURES = {  # output suffix -> source column
    "nota_cn": "NU_NOTA_CN", "nota_ch": "NU_NOTA_CH",
    "nota_lc": "NU_NOTA_LC", "nota_mt": "NU_NOTA_MT",
    "nota_comp1": "NU_NOTA_COMP1", "nota_comp2": "NU_NOTA_COMP2",
    "nota_comp3": "NU_NOTA_COMP3", "nota_comp4": "NU_NOTA_COMP4",
    "nota_comp5": "NU_NOTA_COMP5", "nota_redacao": "NU_NOTA_REDACAO",
}

# ---------------------------------------------------------------- mappings
RACA = {0: "nao declarada", 1: "branca", 2: "preta",
        3: "parda",
        4: "amarela", 5: "indigena", 6: "nao declarada"}

FAIXA = {**{c: "entre 10 e 20" for c in range(1, 6)},     # <17,17,18,19,20
         **{c: "entre 21 e 30" for c in range(6, 12)},    # 21..25, 26-30
         **{c: "entre 31 e 40" for c in (12, 13)},
         **{c: "entre 41 e 50" for c in (14, 15)},
         **{c: "mais de 50" for c in range(16, 21)}}

EC_2011 = {0: "nao informado", 1: "solteiro", 2: "casado", 3: "divorciado", 4: "viuvo"}
EC_OTHER = {0: "solteiro", 1: "casado", 2: "divorciado", 3: "viuvo"}

B, MB, M, MA, A = ("classe baixa", "classe media-baixa", "classe media",
                   "classe media-alta", "classe alta")
# Classes in minimum wages (IBGE-style): baixa <=2 | media-baixa 2-4 | media 4-10 |
# media-alta 10-20 | alta >20.  Each questionnaire bracket goes to the class holding the
# bracket midpoint (tie -> lower class; open top bracket -> its lower bound).
_INC_2012_2015 = dict(A=B, B=B, C=B, D=B, E=MB, F=MB, G=MB, H=M, I=M, J=M, K=M,
                      L=M, M=M, N=MA, O=MA, P=MA, Q=A)
INCOME = {
    2010: dict(A=B, B=B, C=M, D=M, E=MA, F=MA, G=MA, H=B),
    2011: dict(A=B, B=B, C=B, D=B, E=MB, F=M, G=M, H=MA, I=MA, J=A, K=A),
    2012: _INC_2012_2015, 2013: _INC_2012_2015,
    2014: _INC_2012_2015, 2015: _INC_2012_2015,
}
INCOME_COL = {2010: ["Q04", "Q004"], 2011: ["Q004", "Q04"], 2012: ["Q003", "Q3"],
              2013: ["Q003", "Q3"], 2014: ["Q003", "Q3"], 2015: ["Q006"]}


# ---------------------------------------------------------------- stage 1
def find_file(data_dir, year):
    want = f"microdados_enem_{year}.csv"
    for f in os.listdir(data_dir):
        if f.lower() == want:
            return os.path.join(data_dir, f)
    sys.exit(f"missing file {want} in {data_dir}")


def clean(ch, year, inc_col):
    """raw chunk -> person-level frame with PK columns + numeric grades."""
    df = pd.DataFrame(index=ch.index)
    df["ano"] = year

    mun = pd.to_numeric(ch["CO_MUNICIPIO_PROVA"], errors="coerce")
    df["municipio_aplicacao"] = mun.fillna(SENT_INT).astype("int64")

    def coded(col, table, null_value):
        raw = ch[col]
        out = pd.to_numeric(raw, errors="coerce").map(table).fillna(SENT)
        out[raw.isna()] = null_value
        return out

    df["raca"] = coded("TP_COR_RACA", RACA, "nao declarada")
    df["faixa_etaria"] = coded("TP_FAIXA_ETARIA", FAIXA, SENT)
    df["estado_civil"] = coded("TP_ESTADO_CIVIL",
                               EC_2011 if year == 2011 else EC_OTHER, "nao informado")
    df["classe_renda_familiar"] = (ch[inc_col].str.upper().map(INCOME[year])
                                   .fillna(SENT))
    for k, col in MEASURES.items():
        df["v_" + k] = pd.to_numeric(ch[col].str.replace(",", ".", regex=False),
                                     errors="coerce")
    return df


def stage1(path, year, encoding, chunksize, cities):
    hdr = pd.read_csv(path, sep=";", encoding=encoding, nrows=0, dtype=str)
    cols = {c.strip().upper(): c for c in hdr.columns}
    inc_col = next((c for c in INCOME_COL[year] if c in cols), None)
    need = ["CO_MUNICIPIO_PROVA", "NO_MUNICIPIO_PROVA", "TP_COR_RACA",
            "TP_FAIXA_ETARIA", "TP_ESTADO_CIVIL", *MEASURES.values()]
    if inc_col is None:
        sys.exit(f"{year}: income column not found ({INCOME_COL[year]})")
    need.append(inc_col)
    miss = [c for c in need if c not in cols]
    if miss:
        sys.exit(f"{year}: missing columns {miss}")

    keys = [k for k in PK]
    vcols = ["v_" + k for k in MEASURES]
    parts = []
    reader = pd.read_csv(path, sep=";", encoding=encoding, dtype=str,
                         usecols=[cols[c] for c in need], chunksize=chunksize,
                         keep_default_na=False, na_values=[""])
    for ch in reader:
        ch.columns = [c.strip().upper() for c in ch.columns]
        for c in ch.columns:
            ch[c] = ch[c].str.strip().replace("", pd.NA)
        df = clean(ch, year, inc_col)

        code = pd.to_numeric(ch["CO_MUNICIPIO_PROVA"], errors="coerce")
        nm = ch["NO_MUNICIPIO_PROVA"]
        ok = code.notna() & nm.notna()
        for c, n in (pd.DataFrame({"c": code[ok].astype("int64"), "n": nm[ok]})
                     .drop_duplicates("c").itertuples(index=False)):
            cities[c] = n          # later years overwrite earlier ones

        g = df.groupby(keys, sort=False)[vcols].agg(["sum", "count"])
        g.columns = [f"{'s' if a == 'sum' else 'n'}_{v[2:]}" for v, a in g.columns]
        parts.append(g.reset_index())
        print(f"  {year}: {len(df):,} rows read", end="\r", flush=True)
    print()
    base = pd.concat(parts, ignore_index=True)
    return base.groupby(keys, sort=False).sum().reset_index()


# ---------------------------------------------------------------- stage 2
def cube(base, out_csv):
    sums = [f"s_{k}" for k in MEASURES]
    cnts = [f"n_{k}" for k in MEASURES]
    for d in PK:
        base[d] = base[d].astype("category")
    out_cols = PK + [f"media_{k}" for k in MEASURES]
    first = True
    total = 0
    for r in range(len(PK) + 1):
        for kept in itertools.combinations(PK, r):
            kept = list(kept)
            sub = base
            for d in kept:   # unknown values never form their own group
                sub = sub[(sub[d] != (SENT_INT if d == "municipio_aplicacao" else SENT))]
            if kept:
                g = sub.groupby(kept, observed=True)[sums + cnts].sum().reset_index()
            else:
                g = sub[sums + cnts].sum().to_frame().T
            if g.empty:
                continue
            # a group with no grade at all is useless -> dropped
            g = g[g[cnts].sum(axis=1) > 0]
            res = pd.DataFrame(index=g.index)
            for d in PK:
                if d in kept:
                    res[d] = g[d].astype("Int64") if d in ("ano", "municipio_aplicacao") \
                        else g[d].astype(object)
                else:
                    res[d] = (pd.array([pd.NA] * len(g), dtype="Int64")
                              if d in ("ano", "municipio_aplicacao")
                              else pd.Series([None] * len(g), index=g.index, dtype=object))
            for k in MEASURES:
                n = g[f"n_{k}"]
                res[f"media_{k}"] = (g[f"s_{k}"] / n).where(n > 0)
            res[out_cols].to_csv(out_csv, sep=";", index=False, header=first,
                                 mode="w" if first else "a", na_rep="")
            first = False
            total += len(res)
        print(f"  cube: {total:,} rows written", end="\r", flush=True)
    print()
    return total


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out-dir", default="dw")
    ap.add_argument("--encoding", default="latin-1")
    ap.add_argument("--chunksize", type=int, default=500_000)
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)

    cities, bases = {}, []
    for y in YEARS:
        print(f"year {y}")
        bases.append(stage1(find_file(a.data_dir, y), y, a.encoding, a.chunksize, cities))
    base = pd.concat(bases, ignore_index=True)
    del bases

    pd.DataFrame(sorted(cities.items()), columns=["municipio_aplicacao", "municipio_nome"]) \
        .to_csv(os.path.join(a.out_dir, "dim_cidade.csv"), sep=";", index=False)

    out = os.path.join(a.out_dir, "fato_media_grupo_cidade.csv")
    n = cube(base, out)
    print(f"done: {n:,} fact rows, {len(cities):,} cities")


if __name__ == "__main__":
    main()

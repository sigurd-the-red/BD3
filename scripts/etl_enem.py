import itertools
from pathlib import Path

import pandas as pd

YEARS = range(2010, 2016)
SENT = "?"
SENT_INT = -1

PK = [
    "ano",
    "municipio_aplicacao",
    "raca",
    "classe_renda_familiar",
    "faixa_etaria",
    "estado_civil",
]

MEASURES = {
    "nota_cn": "NU_NOTA_CN",
    "nota_ch": "NU_NOTA_CH",
    "nota_lc": "NU_NOTA_LC",
    "nota_mt": "NU_NOTA_MT",
    "nota_comp1": "NU_NOTA_COMP1",
    "nota_comp2": "NU_NOTA_COMP2",
    "nota_comp3": "NU_NOTA_COMP3",
    "nota_comp4": "NU_NOTA_COMP4",
    "nota_comp5": "NU_NOTA_COMP5",
    "nota_redacao": "NU_NOTA_REDACAO",
}

RACA = {
    0: "nao declarada",
    1: "branca",
    2: "preta",
    3: "parda",
    4: "amarela",
    5: "indigena",
    6: "nao declarada",
}

FAIXA = {
    **{c: "entre 10 e 20" for c in range(1, 6)},
    **{c: "entre 21 e 30" for c in range(6, 12)},
    **{c: "entre 31 e 40" for c in (12, 13)},
    **{c: "entre 41 e 50" for c in (14, 15)},
    **{c: "mais de 50" for c in range(16, 21)},
}

EC_2011 = {0: "nao informado", 1: "solteiro", 2: "casado", 3: "divorciado", 4: "viuvo"}
EC_OTHER = {0: "solteiro", 1: "casado", 2: "divorciado", 3: "viuvo"}

B, MB, M, MA, A = (
    "classe baixa",
    "classe media-baixa",
    "classe media",
    "classe media-alta",
    "classe alta",
)

_INC_2012_2015 = {
    "A": B,
    "B": B,
    "C": B,
    "D": B,
    "E": MB,
    "F": MB,
    "G": MB,
    "H": M,
    "I": M,
    "J": M,
    "K": M,
    "L": M,
    "M": M,
    "N": MA,
    "O": MA,
    "P": MA,
    "Q": A,
}
INCOME = {
    2010: {"A": B, "B": B, "C": M, "D": M, "E": MA, "F": MA, "G": MA, "H": B},
    2011: {
        "A": B,
        "B": B,
        "C": B,
        "D": B,
        "E": MB,
        "F": M,
        "G": M,
        "H": MA,
        "I": MA,
        "J": A,
        "K": A,
    },
    2012: _INC_2012_2015,
    2013: _INC_2012_2015,
    2014: _INC_2012_2015,
    2015: _INC_2012_2015,
}
INCOME_COL = {
    2010: ["Q04", "Q004"],
    2011: ["Q004", "Q04"],
    2012: ["Q003", "Q3"],
    2013: ["Q003", "Q3"],
    2014: ["Q003", "Q3"],
    2015: ["Q006"],
}


def transform(ch, year, inc_col):
    df = pd.DataFrame(index=ch.index)
    df["ano"] = year
    df["municipio_aplicacao"] = (
        pd.to_numeric(ch["CO_MUNICIPIO_PROVA"], errors="coerce")
        .fillna(SENT_INT)
        .astype("int64")
    )

    code = lambda col, table, default: (
        pd.to_numeric(ch[col], errors="coerce")
        .map(table)
        .fillna(SENT)
        .where(ch[col].notna(), default)
    )

    df["raca"] = code("TP_COR_RACA", RACA, "nao declarada")
    df["faixa_etaria"] = code("TP_FAIXA_ETARIA", FAIXA, SENT)
    df["estado_civil"] = code(
        "TP_ESTADO_CIVIL", EC_2011 if year == 2011 else EC_OTHER, "nao informado"
    )
    df["classe_renda_familiar"] = ch[inc_col].str.upper().map(INCOME[year]).fillna(SENT)

    for k, col in MEASURES.items():
        df["v_" + k] = pd.to_numeric(
            ch[col].str.replace(",", ".", regex=False), errors="coerce"
        )

    return df


def extract(path, year, cities):
    encoding, chunksize = "latin-1", 500_000

    hdr = pd.read_csv(path, sep=";", encoding=encoding, nrows=0, dtype=str)
    cols = {c.strip().upper(): c for c in hdr.columns}

    inc_col = next((c for c in INCOME_COL[year] if c in cols), None)
    inc_col = cols[inc_col].strip().upper() if inc_col else None

    need = [
        "CO_MUNICIPIO_PROVA",
        "NO_MUNICIPIO_PROVA",
        "TP_COR_RACA",
        "TP_FAIXA_ETARIA",
        "TP_ESTADO_CIVIL",
        *MEASURES.values(),
    ]

    if inc_col is None:
        raise ValueError(f"{year}: income column not found ({INCOME_COL[year]})")
    need.append(inc_col)
    miss = [c for c in need if c not in cols]
    if miss:
        raise ValueError(f"{year}: missing columns {miss}")

    parts = []
    reader = pd.read_csv(
        path,
        sep=";",
        encoding=encoding,
        dtype=str,
        usecols=[cols[c] for c in need],
        chunksize=chunksize,
        keep_default_na=False,
        na_values=[""],
    )
    for ch in reader:
        ch.columns = [c.strip().upper() for c in ch.columns]
        for c in ch.columns:
            ch[c] = ch[c].str.strip().replace("", pd.NA)
        df = transform(ch, year, inc_col)

        cities.update(
            ch.set_index("CO_MUNICIPIO_PROVA")["NO_MUNICIPIO_PROVA"].dropna().to_dict()
        )

        g = df.groupby(PK)[[f"v_{k}" for k in MEASURES]].agg(["sum", "count"])
        g.columns = [f"{'s' if a == 'sum' else 'n'}_{v[2:]}" for v, a in g.columns]

        parts.append(g.reset_index())

        print(f"  {year}: {len(df):,} rows read", end="\r", flush=True)

    print()
    base = pd.concat(parts, ignore_index=True)

    return base.groupby(PK).sum().reset_index()


def load(base, out_csv):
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
            for d in kept:
                sub = sub[
                    (sub[d] != (SENT_INT if d == "municipio_aplicacao" else SENT))
                ]
            if kept:
                g = sub.groupby(kept, observed=True)[sums + cnts].sum().reset_index()
            else:
                g = sub[sums + cnts].sum().to_frame().T
            if g.empty:
                continue
            g = g[g[cnts].sum(axis=1) > 0]

            res = g.reindex(columns=kept).copy()

            for d in PK:
                if d not in kept:
                    res[d] = pd.NA

            res = res[PK]

            for k in MEASURES:
                n = g[f"n_{k}"]
                res[f"media_{k}"] = (g[f"s_{k}"] / n).where(n > 0)
            res[out_cols].to_csv(
                out_csv,
                sep=";",
                index=False,
                header=first,
                mode="w" if first else "a",
                na_rep="",
            )
            first = False
            total += len(res)
        print(f"  cube: {total:,} rows written", end="\r", flush=True)
    print()
    return total


DATA_DIR = Path("./data/csv")
OUT_DIR = Path("./data/dw")

OUT_DIR.mkdir(parents=True, exist_ok=True)

cities = {}

base = pd.concat(
    [extract(DATA_DIR / f"MICRODADOS_ENEM_{year}.csv", year, cities) for year in YEARS],
    ignore_index=True,
)

pd.DataFrame(
    sorted(cities.items()),
    columns=["municipio_aplicacao", "municipio_nome"],
).to_csv(OUT_DIR / "dim_cidade.csv", sep=";", index=False)

n = load(base, OUT_DIR / "fato_media_grupo_cidade.csv")

print(f"done: {n:,} fact rows, {len(cities):,} cities")

import itertools
import sqlite3
from pathlib import Path

import pandas as pd

SENT = "?"
SENT_INT = -1

PK = [
    "municipio_aplicacao",
    "raca",
    "classe_renda_familiar",
    "faixa_etaria",
    "estado_civil",
    "genero",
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

ESTADO_CIVIL = {0: "solteiro", 1: "casado", 2: "divorciado", 3: "viuvo"}

GENERO = {"M": "masculino", "F": "feminino"}

B, MB, M, MA, A = (
    "classe baixa",
    "classe media-baixa",
    "classe media",
    "classe media-alta",
    "classe alta",
)

INCOME = {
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
INCOME_COL = "Q006"


def transform(ch):
    df = pd.DataFrame(index=ch.index)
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
    df["estado_civil"] = code("TP_ESTADO_CIVIL", ESTADO_CIVIL, "nao informado")
    df["genero"] = ch["TP_SEXO"].str.upper().map(GENERO).fillna(SENT)
    df["classe_renda_familiar"] = ch[INCOME_COL].str.upper().map(INCOME).fillna(SENT)

    for k, col in MEASURES.items():
        df["v_" + k] = pd.to_numeric(
            ch[col].str.replace(",", ".", regex=False), errors="coerce"
        )

    return df


def extract(path, cities):
    encoding, chunksize = "latin-1", 500_000

    hdr = pd.read_csv(path, sep=";", encoding=encoding, nrows=0, dtype=str)
    cols = {c.strip().upper(): c for c in hdr.columns}

    need = [
        "CO_MUNICIPIO_PROVA",
        "NO_MUNICIPIO_PROVA",
        "TP_COR_RACA",
        "TP_FAIXA_ETARIA",
        "TP_ESTADO_CIVIL",
        "TP_SEXO",
        *MEASURES.values(),
        INCOME_COL,
    ]

    miss = [c for c in need if c not in cols]
    if miss:
        raise ValueError(f"missing columns {miss}")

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
        df = transform(ch)

        codes = pd.to_numeric(ch["CO_MUNICIPIO_PROVA"], errors="coerce")
        names = ch["NO_MUNICIPIO_PROVA"]
        ok = codes.notna() & names.notna()
        cities.update(zip(codes[ok].astype("int64"), names[ok]))

        g = df.groupby(PK)[[f"v_{k}" for k in MEASURES]].agg(["sum", "count"])
        g.columns = [f"{'s' if a == 'sum' else 'n'}_{v[2:]}" for v, a in g.columns]

        parts.append(g.reset_index())

        print(f"  {len(df):,} rows read", end="\r", flush=True)

    print()
    base = pd.concat(parts, ignore_index=True)

    return base.groupby(PK).sum().reset_index()


def load(base, con):
    sums = [f"s_{k}" for k in MEASURES]
    cnts = [f"n_{k}" for k in MEASURES]
    for d in PK:
        base[d] = base[d].astype("category")
    out_cols = PK + [f"media_{k}" for k in MEASURES]
    con.execute("DROP TABLE IF EXISTS fato_media_grupo_cidade")
    con.execute(
        "CREATE TABLE fato_media_grupo_cidade ("
        "municipio_aplicacao INTEGER, "
        "raca TEXT, classe_renda_familiar TEXT, faixa_etaria TEXT, "
        "estado_civil TEXT, genero TEXT, "
        + ", ".join(f"media_{k} REAL" for k in MEASURES)
        + ")"
    )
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

            res[out_cols].to_sql(
                "fato_media_grupo_cidade", con, if_exists="append", index=False
            )
            total += len(res)
        print(f"  cube: {total:,} rows written", end="\r", flush=True)
    print()
    return total


DATA_FILE = Path("./data/csv/MICRODADOS_ENEM_2015.csv")
OUT_DIR = Path("./data/dw")
DATABASE_FILE = OUT_DIR / "enem.sqlite"

OUT_DIR.mkdir(parents=True, exist_ok=True)

cities = {}

base = extract(DATA_FILE, cities)

con = sqlite3.connect(DATABASE_FILE)
pd.DataFrame(
    sorted(cities.items()),
    columns=["municipio_aplicacao", "municipio_nome"],
).to_sql("dim_cidade", con, if_exists="replace", index=False)

n = load(base, con)
con.close()

print(f"done: {n:,} fact rows, {len(cities):,} cities")

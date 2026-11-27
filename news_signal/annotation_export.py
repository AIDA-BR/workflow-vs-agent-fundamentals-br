"""Junta as respostas da anotação com os dados das notícias e gera um .zip para o time.

Entrada:
* uma pasta com um JSON por resposta (``n001.json``, ...), baixada do banco da página de anotação;
* ``data/news/annotation_key.csv`` (estrato e termos da lista, por notícia);
* ``data/news/clean.sqlite`` (título, fonte, data e link de cada notícia).

Saída: ``<out>/anotacoes.csv`` (com o texto completo e limpo de cada notícia), ``<out>/LEIAME.md``
e o .zip com os dois.

    cd news_signal && uv run annotation_export.py --labels <pasta dos JSON> --out ../data/news/export
"""

import argparse
import json
import sqlite3
import zipfile
from datetime import date
from pathlib import Path

import pandas as pd

import lexicon
from annotation_sample import KEY_PATH
from clean_texts import CLEAN_DB

FIELDS = ["env", "tipo", "empresa", "tom", "nota", "updatedAt"]
LABELS_PT = {
    "env": {"sim": "Sim", "nao": "Não", "duvida": "Em dúvida"},
    "tipo": {
        "incidente_sancao": "Incidente ou sanção",
        "licenciamento": "Licenciamento",
        "transicao": "Transição energética",
        "esg": "ESG corporativo",
        "clima_hidrico": "Clima e água",
        "outro": "Outro",
    },
    "empresa": {"sim": "Sim, é sobre ela", "cita": "Só cita de passagem", "nao": "Não é sobre ela"},
    "tom": {"boa": "Boa", "ruim": "Ruim", "neutra": "Neutra"},
}
STRATA_PT = {"titulo": "termo no título", "so_texto": "termo só no texto", "sem_termo": "sem termo"}


def read_labels(folder: Path) -> pd.DataFrame:
    rows = []
    for path in sorted(folder.glob("*.json")):
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        body = doc.get("data", doc) if isinstance(doc, dict) else {}
        rows.append({"item_id": path.stem, **{k: body.get(k) for k in FIELDS}})
    return pd.DataFrame(rows)


def is_complete(r) -> bool:
    if not r.env or not r.empresa:
        return False
    return r.env == "nao" or bool(r.tipo and r.tom)


def build(
    labels: pd.DataFrame, key_path: Path = KEY_PATH, clean_db: Path = CLEAN_DB
) -> pd.DataFrame:
    key = pd.read_csv(key_path)
    meta = pd.read_sql(
        "SELECT gnews_url, source, title_clean, decoded_url, text_clean FROM articles",
        sqlite3.connect(clean_db),
    )
    df = key.merge(meta, on="gnews_url", how="left").merge(labels, on="item_id", how="left")
    for where in ("title", "text"):
        cols = [f"env_{where}_{c}" for c in lexicon.CATEGORIES]
        df[f"lista_{where}"] = df[cols].apply(
            lambda r: ";".join(c for c, col in zip(lexicon.CATEGORIES, cols) if r[col] > 0), axis=1
        )
    df["completa"] = df.apply(is_complete, axis=1)
    out = pd.DataFrame(
        {
            "id": df.item_id,
            "ticker": df.ticker,
            "data": df.published_at.str[:10],
            "fonte": df.source,
            "titulo": df.title_clean,
            "link": df.decoded_url,
            "estrato": df.stratum,
            "lista_termos_titulo": df.lista_title,
            "lista_termos_texto": df.lista_text,
            "ambiental": df.env,
            "tipo": df.tipo,
            "sobre_empresa": df.empresa,
            "efeito": df.tom,
            "observacao": df.nota,
            "completa": df.completa,
            "respondida_em": df.updatedAt,
            "texto": df.text_clean,
        }
    )
    return out.sort_values("id").reset_index(drop=True)


def _counts(series: pd.Series, names: dict[str, str]) -> str:
    vc = series.fillna("(vazio)").value_counts()
    return " · ".join(f"{names.get(k, k)}: {v}" for k, v in vc.items())


def readme(df: pd.DataFrame) -> str:
    env = df[df.ambiental.isin(["sim", "duvida"])]
    by_stratum = (
        df.groupby("estrato")
        .ambiental.apply(lambda s: f"{(s == 'sim').sum()} de {len(s)}")
        .to_dict()
    )
    lines = [
        "# Anotação de notícias ambientais",
        "",
        f"Exportado em {date.today():%d/%m/%Y}. {len(df)} notícias, {df.completa.sum()} com resposta completa.",
        "",
        "Amostra da busca ambiental das 9 ações do paper (nov/2025 a out/2026), só notícias que citam a "
        "empresa. Detalhes do processo e o guia de anotação por grupo estão em `environment.md`, na "
        "branch `exp/news-signal`.",
        "",
        "## Colunas de `anotacoes.csv`",
        "",
        "| Coluna | Conteúdo |",
        "|---|---|",
        "| `id` | identificador na página de anotação (n001 a n199) |",
        "| `ticker`, `data`, `fonte`, `titulo`, `link` | dados da notícia; o link abre o original |",
        "| `estrato` | como a notícia entrou na amostra: `titulo` (termo ambiental no título), `so_texto` (termo só no texto), `sem_termo` (nenhum termo da lista). Não era mostrado durante a anotação |",
        "| `lista_termos_titulo`, `lista_termos_texto` | grupos que a lista de termos v0 encontrou no título e no texto |",
        "| `ambiental` | `sim`, `nao` ou `duvida` |",
        "| `tipo` | `incidente_sancao`, `licenciamento`, `transicao`, `esg`, `clima_hidrico` ou `outro` (vazio quando não é ambiental) |",
        "| `sobre_empresa` | `sim`, `cita` (só de passagem) ou `nao` |",
        "| `efeito` | efeito provável na ação: `boa`, `ruim` ou `neutra` (vazio quando não é ambiental) |",
        "| `observacao` | comentário livre de quem anotou |",
        "| `completa` | todas as perguntas obrigatórias respondidas |",
        "| `respondida_em` | data e hora (UTC) da última alteração |",
        "| `texto` | texto completo da notícia, já limpo |",
        "",
        'A coluna `texto` traz o texto completo da notícia, já limpo (sem listas de "leia também" e rodapés), como foi mostrado na anotação, mas sem o corte de 5.000 caracteres da página.',
        "",
        "## Resumo das respostas",
        "",
        f"- **É ambiental:** {_counts(df.ambiental, LABELS_PT['env'])}",
        f"- **Ambientais (sim ou dúvida) por tipo:** {_counts(env.tipo, LABELS_PT['tipo'])}",
        f"- **Sobre a empresa:** {_counts(df.sobre_empresa, LABELS_PT['empresa'])}",
        f"- **Efeito, nas ambientais:** {_counts(env.efeito, LABELS_PT['tom'])}",
        "- **Ambientais por estrato:** "
        + " · ".join(f"{STRATA_PT.get(k, k)}: {v}" for k, v in by_stratum.items()),
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--labels", type=Path, required=True, help="pasta com um JSON por resposta")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    df = build(read_labels(args.labels))
    args.out.mkdir(parents=True, exist_ok=True)
    csv_path, readme_path = args.out / "anotacoes.csv", args.out / "LEIAME.md"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    readme_path.write_text(readme(df), encoding="utf-8")
    zip_path = args.out / f"anotacoes_ambientais_{date.today():%Y-%m-%d}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(csv_path, csv_path.name)
        zf.write(readme_path, readme_path.name)
    print(readme(df))
    print(f"zip: {zip_path} ({zip_path.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()

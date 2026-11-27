"""Classificador ambiental treinado nas anotações manuais (sem LLM).

Quatro modelos, um por pergunta da anotação:

* ``ambiental``: sim ou não (todas as notícias). A decisão final exige que a lista de termos também
  encontre algum termo na notícia;
* ``tipo``: incidente/sanção, licenciamento, transição, ESG, clima/água ou outro (só ambientais);
* ``efeito``: boa, ruim ou neutra para a ação (só ambientais);
* ``empresa``: a notícia é sobre a empresa ou só a cita (todas).

Atributos: TF-IDF de palavras e pares de palavras do título (que entra duas vezes, para pesar
mais) e do texto, sem acento e em minúsculas, com os termos mais informativos escolhidos por qui-
quadrado dentro do treino; mais as contagens de cada grupo da lista de termos no título e no texto.

    cd news_signal
    uv run env_classifier.py                 # treina com as 199 anotações e classifica o corpus
    uv run env_classifier.py --model logreg  # o mesmo com regressão logística
"""

import argparse
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, ClassifierMixin, clone
from sklearn.compose import ColumnTransformer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.feature_selection import SelectKBest, chi2
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import FunctionTransformer, LabelEncoder
from sklearn.utils.class_weight import compute_sample_weight
from xgboost import XGBClassifier

import lexicon
from annotation_sample import KEY_PATH
from clean_texts import CLEAN_DB
from fetch_bodies import NEWS_DIR, PAPER9

EXPORT_CSV = NEWS_DIR / "export" / "anotacoes.csv"
PREDICTIONS_DB = NEWS_DIR / "env_predictions.sqlite"
LEX_COLS = [f"env_{w}_{c}" for w in ("title", "text") for c in lexicon.CATEGORIES]
TARGETS = ("ambiental", "tipo", "efeito", "empresa")


class Encoded(BaseEstimator, ClassifierMixin):
    """Envolve um classificador que só aceita rótulos inteiros (XGBoost) e equilibra as classes."""

    def __init__(self, estimator, balanced: bool = True):
        self.estimator = estimator
        self.balanced = balanced

    def fit(self, X, y):
        self.le_ = LabelEncoder().fit(y)
        self.classes_ = self.le_.classes_
        encoded = self.le_.transform(y)
        weights = compute_sample_weight("balanced", encoded) if self.balanced else None
        self.est_ = clone(self.estimator).fit(X, encoded, sample_weight=weights)
        return self

    def predict(self, X):
        return self.le_.inverse_transform(self.est_.predict(X))

    def predict_proba(self, X):
        return self.est_.predict_proba(X)


def features(k: int = 300) -> ColumnTransformer:
    text = make_pipeline(
        TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True, max_features=20000),
        SelectKBest(chi2, k=k),
    )
    return ColumnTransformer(
        [("texto", text, "doc"), ("lista", FunctionTransformer(np.log1p), LEX_COLS)]
    )


def make_model(name: str = "xgb", seed: int = 0) -> Pipeline:
    if name == "xgb":
        clf = Encoded(
            XGBClassifier(
                n_estimators=300,
                max_depth=3,
                learning_rate=0.05,
                subsample=0.8,
                colsample_bytree=0.5,
                reg_lambda=1.0,
                n_jobs=4,
                random_state=seed,
            )
        )
    elif name == "logreg":
        clf = LogisticRegression(max_iter=3000, class_weight="balanced", C=2.0, random_state=seed)
    else:
        raise ValueError(f"modelo desconhecido: {name}")
    return Pipeline([("atributos", features()), ("modelo", clf)])


def add_doc(df: pd.DataFrame) -> pd.DataFrame:
    title = df.title_clean.fillna("")
    df["doc"] = (title + "\n" + title + "\n" + df.text_clean.fillna("")).map(lexicon.fold)
    return df


def _articles(clean_db: Path = CLEAN_DB) -> pd.DataFrame:
    cols = ", ".join(LEX_COLS)
    return pd.read_sql(
        f"SELECT gnews_url, ticker, kind, origem, published_at, source, title_clean, text_clean,"
        f" mentions_company, dup_of, {cols} FROM articles",
        sqlite3.connect(clean_db),
    )


def load_gold(key_path: Path = KEY_PATH, export_csv: Path = EXPORT_CSV) -> pd.DataFrame:
    key = pd.read_csv(key_path)[["item_id", "gnews_url", "stratum"]]
    labels = pd.read_csv(export_csv)[["id", "ambiental", "tipo", "sobre_empresa", "efeito"]]
    df = key.merge(labels, left_on="item_id", right_on="id").merge(_articles(), on="gnews_url")
    df["empresa"] = np.where(df.sobre_empresa == "sim", "sim", "cita_ou_nao")
    return add_doc(df).reset_index(drop=True)


def load_corpus() -> pd.DataFrame:
    """Notícias canônicas das 9 ações (coleta diária e busca ambiental) que citam a empresa."""
    df = _articles()
    keep = df.dup_of.isna() & df.mentions_company.astype(bool)
    keep &= df.ticker.isin(PAPER9) | (df.kind == "env")
    return add_doc(df[keep].copy()).reset_index(drop=True)


def training_sets(gold: pd.DataFrame) -> dict[str, tuple[pd.DataFrame, pd.Series]]:
    env = gold[gold.ambiental == "sim"]
    return {
        "ambiental": (gold, gold.ambiental),
        "tipo": (env, env.tipo),
        "efeito": (env, env.efeito),
        "empresa": (gold, gold.empresa),
    }


def train(gold: pd.DataFrame, name: str = "xgb") -> dict[str, Pipeline]:
    return {t: make_model(name).fit(X, y) for t, (X, y) in training_sets(gold).items()}


def predict(models: dict[str, Pipeline], df: pd.DataFrame) -> pd.DataFrame:
    out = df[
        ["gnews_url", "ticker", "kind", "origem", "published_at", "source", "title_clean"]
    ].copy()
    for target, model in models.items():
        proba = model.predict_proba(df)
        classes = np.asarray(model.classes_)
        out[target] = classes[proba.argmax(axis=1)]
        out[f"p_{target}"] = proba.max(axis=1)
        if target == "ambiental":
            out["p_ambiental"] = proba[:, list(classes).index("sim")]
    # Regra final (escolhida na validação cruzada, ver evaluate_classifiers.py): é ambiental quando a
    # lista de termos E o modelo concordam. Precisão ~92% e cobertura ~86% nas anotações, contra
    # 88% e 92% da lista sozinha; para o estudo de evento, um falso evento custa mais que um perdido.
    out["lista"] = (df[LEX_COLS].sum(axis=1) > 0).to_numpy()
    out["ambiental_modelo"] = out["ambiental"]
    out["ambiental"] = np.where(out.lista & (out.ambiental_modelo == "sim"), "sim", "nao")
    out["fonte_rotulo"] = "modelo"
    return out


def apply_manual(pred: pd.DataFrame, gold: pd.DataFrame) -> pd.DataFrame:
    """Onde há anotação manual, ela substitui a previsão do modelo."""
    manual = gold.set_index("gnews_url")
    rows = pred.gnews_url.isin(manual.index)
    for target in TARGETS:
        pred.loc[rows, target] = pred.loc[rows, "gnews_url"].map(manual[target]).to_numpy()
    pred.loc[rows, "p_ambiental"] = (pred.loc[rows, "ambiental"] == "sim").astype(float)
    pred.loc[rows, "fonte_rotulo"] = "manual"
    not_env = pred.ambiental != "sim"
    pred.loc[not_env, ["tipo", "efeito"]] = None
    return pred


def summary(pred: pd.DataFrame) -> str:
    env = pred[pred.ambiental == "sim"]
    lines = [
        f"notícias classificadas: {len(pred)} ({(pred.fonte_rotulo == 'manual').sum()} com anotação manual)",
        f"ambientais: {len(env)} ({len(env) / len(pred):.0%})",
        "  por origem: "
        + str(
            pred.groupby(["kind", "origem"])
            .ambiental.apply(lambda s: f"{(s == 'sim').sum()} de {len(s)}")
            .to_dict()
        ),
        "  por tipo: " + str(env.tipo.value_counts().to_dict()),
        "  por efeito: " + str(env.efeito.value_counts().to_dict()),
        "  sobre a empresa: " + str(env.empresa.value_counts().to_dict()),
        "  por empresa: " + str(env.ticker.value_counts().to_dict()),
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--model", default="xgb", choices=["xgb", "logreg"])
    args = parser.parse_args()

    gold = load_gold()
    models = train(gold, args.model)
    pred = apply_manual(predict(models, load_corpus()), gold)
    with sqlite3.connect(PREDICTIONS_DB) as db:
        pred.to_sql("predictions", db, if_exists="replace", index=False)
    print(summary(pred))
    print(f"gravado: {PREDICTIONS_DB}")


if __name__ == "__main__":
    main()

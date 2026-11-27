"""Compara classificadores contra as 199 notícias anotadas à mão, por validação cruzada.

* ``Lista de termos``: a lista v0 (ambiental = algum termo no título ou no texto; tipo = grupo com
  mais ocorrências). Não prevê efeito e assume que a notícia é sobre a empresa.
* ``Regressão logística`` e ``XGBoost``: os modelos de ``env_classifier.py``, treinados nas
  anotações. Cada notícia é prevista por um modelo que não a viu (5 partes), e a validação é
  repetida com 5 sorteios diferentes das partes; a tabela mostra a média e, entre parênteses, a
  faixa entre o pior e o melhor sorteio.

Tipo e efeito são medidos nas notícias que a anotação marcou como ambientais. Grava
``data/news/eval_classifiers.md``.

    cd news_signal && uv run evaluate_classifiers.py
"""

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict

import lexicon
from env_classifier import load_gold, make_model, training_sets
from fetch_bodies import NEWS_DIR

REPORT = NEWS_DIR / "eval_classifiers.md"
SEEDS = range(5)


def lexicon_predictions(gold: pd.DataFrame) -> dict[str, pd.Series]:
    cats = list(lexicon.CATEGORIES)
    hits = np.stack([gold[f"env_title_{c}"] + gold[f"env_text_{c}"] for c in cats], axis=1)
    env = np.where(hits.sum(axis=1) > 0, "sim", "nao")
    tipo = np.where(env == "sim", np.array(cats)[hits.argmax(axis=1)], "nenhum")
    return {
        "ambiental": pd.Series(env, index=gold.index),
        "tipo": pd.Series(tipo, index=gold.index),
        "empresa": pd.Series("sim", index=gold.index),
    }


def cv_predictions(gold: pd.DataFrame, name: str, seed: int) -> dict[str, pd.Series]:
    preds = {}
    for target, (X, y) in training_sets(gold).items():
        cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
        preds[target] = pd.Series(
            cross_val_predict(make_model(name, seed), X, y, cv=cv), index=X.index
        )
    return preds


def metrics(gold: pd.DataFrame, pred: dict[str, pd.Series]) -> dict[str, float]:
    env_idx = gold.index[gold.ambiental == "sim"]
    y_env, p_env = gold.ambiental == "sim", pred["ambiental"] == "sim"
    m = {
        "Ambiental: acurácia": accuracy_score(y_env, p_env),
        "Ambiental: precisão": precision_score(y_env, p_env, zero_division=0),
        "Ambiental: cobertura": recall_score(y_env, p_env, zero_division=0),
        "Ambiental: F1": f1_score(y_env, p_env, zero_division=0),
        "Tipo: acurácia": accuracy_score(gold.tipo[env_idx], pred["tipo"][env_idx]),
        "Tipo: F1 macro": f1_score(
            gold.tipo[env_idx], pred["tipo"][env_idx], average="macro", zero_division=0
        ),
        "Sobre a empresa: acurácia": accuracy_score(gold.empresa, pred["empresa"]),
    }
    if "efeito" in pred:
        y, p = gold.efeito[env_idx], pred["efeito"][env_idx]
        m["Efeito: acurácia"] = accuracy_score(y, p)
        m["Efeito: F1 macro"] = f1_score(y, p, average="macro", zero_division=0)
    for stratum, g in gold.groupby("stratum"):
        m[f"Ambiental: acurácia no estrato {stratum}"] = accuracy_score(
            g.ambiental == "sim", pred["ambiental"][g.index] == "sim"
        )
    return m


def fmt(values: list[float]) -> str:
    if not values or all(pd.isna(values)):
        return "—"
    if len(values) == 1:
        return f"{values[0]:.0%}"
    return f"{np.mean(values):.0%} ({min(values):.0%}–{max(values):.0%})"


def main() -> None:
    gold = load_gold()
    results: dict[str, dict[str, list[float]]] = {}
    results["Lista de termos"] = {
        k: [v] for k, v in metrics(gold, lexicon_predictions(gold)).items()
    }
    for label, name in (("Regressão logística", "logreg"), ("XGBoost", "xgb")):
        runs = [metrics(gold, cv_predictions(gold, name, seed)) for seed in SEEDS]
        results[label] = {k: [r[k] for r in runs] for k in runs[0]}
    rows = list(results["XGBoost"])
    table = pd.DataFrame(
        {method: [fmt(res.get(r, [np.nan])) for r in rows] for method, res in results.items()},
        index=rows,
    )
    text = (
        f"# Classificadores contra a anotação manual\n\n{len(gold)} notícias anotadas, "
        f"{(gold.ambiental == 'sim').sum()} ambientais. Tipo e efeito medidos nas ambientais. "
        "Modelos: média de 5 validações cruzadas (faixa entre parênteses).\n\n"
        + table.to_markdown()
        + "\n"
    )
    REPORT.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()

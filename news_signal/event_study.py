"""Estudo de evento: notícia ambiental mexe com o preço da ação?

Para cada notícia ambiental sobre uma das 9 empresas (busca ambiental, classificada por
``env_classifier.py``), comparamos o retorno da ação com o que seria esperado naquele dia dado o
mercado (BOVA11) e o setor (média dos pares, sem a própria ação). A diferença é o retorno anormal
("surpresa").

* Dia 0: o primeiro pregão na data da notícia ou depois dela (data em Brasília). As notícias da
  busca retroativa só têm a data, então a janela principal é [0, +1]: cobre a notícia publicada
  depois do fechamento.
* Eventos: notícias seguidas da mesma empresa (até 3 pregões de distância) viram um único evento,
  datado pela primeira.
* Esperado: regressão do retorno da ação no mercado e no setor nos pregões [-130, -11] antes do
  evento (mínimo de 60 pregões).
* Testes: média do retorno anormal padronizado (SCAR) por grupo; retorno "com sinal" (multiplicado
  por +1 quando o efeito esperado é bom e -1 quando é ruim), que testa se a direção prevista bate;
  tamanho do movimento contra dias sorteados sem notícia ambiental (placebo); e veredito por
  empresa com correção de Benjamini-Hochberg.

    cd news_signal && uv run event_study.py
"""

import argparse
import math
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from env_classifier import PREDICTIONS_DB
from fetch_bodies import NEWS_DIR, REPO_ROOT

QLIB_DIR = REPO_ROOT / "data" / "qlib_data_news" / "qlib_data"
REPORT = NEWS_DIR / "event_study.md"
EVENTS_CSV = NEWS_DIR / "event_study_events.csv"
MARKET = "BOVA11"
SECTOR_OF = {
    "ALUP11": "energia_eletrica",
    "AURE3": "energia_eletrica",
    "CPLE3": "energia_eletrica",
    "ENEV3": "energia_eletrica",
    "EQTL3": "energia_eletrica",
    "PETR4": "petroleo_e_gas",
    "RECV3": "petroleo_e_gas",
    "VALE3": "extracao_mineral",
}
ESTIMATION = (-130, -11)
MIN_ESTIMATION = 60
WINDOWS = {"[-5,-1]": (-5, -1), "[0,0]": (0, 0), "[0,+1]": (0, 1), "[0,+5]": (0, 5)}
MAIN_WINDOW = "[0,+1]"
CLUSTER_GAP = 3
MIN_EVENTS_VERDICT = 5
SIGN = {"boa": 1, "ruim": -1}


# ---------------------------------------------------------------------------
# preços
# ---------------------------------------------------------------------------


def read_calendar(qlib_dir: Path = QLIB_DIR) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(pd.read_csv(qlib_dir / "calendars" / "day.txt", header=None)[0])


def read_close(ticker: str, calendar: pd.DatetimeIndex, qlib_dir: Path = QLIB_DIR) -> pd.Series:
    """Fechamento ajustado de um ticker no formato .day.bin do qlib (1º valor = início no calendário)."""
    path = qlib_dir / "features" / ticker.lower() / "close.day.bin"
    if not path.exists():
        return pd.Series(dtype=float)
    raw = np.fromfile(path, dtype="<f4")
    start = int(raw[0])
    values = raw[1:]
    return pd.Series(values, index=calendar[start : start + len(values)], name=ticker)


def sector_members(sector: str, qlib_dir: Path = QLIB_DIR) -> set[str]:
    members = set()
    for name in (f"sector_{sector}.txt", f"sector_emp_adm_part_{sector}.txt"):
        path = qlib_dir / "instruments" / name
        if path.exists():
            members |= set(pd.read_csv(path, sep="\t", header=None)[0])
    return members


def returns_panel(tickers: list[str], calendar: pd.DatetimeIndex) -> pd.DataFrame:
    """Retornos diários simples: ação, mercado e setor (média dos pares sem a própria ação).

    O calendário do bundle tem domingos e feriados a partir de ago/2026, dias sem preço nenhum. Os
    pregões são os dias em que o mercado (BOVA11) tem preço; o resto do calendário é descartado
    antes de calcular retornos, para um dia vazio não apagar o retorno do pregão seguinte.
    """
    market_close = read_close(MARKET, calendar)
    trading = market_close.dropna().index

    def ret(ticker: str) -> pd.Series:
        close = read_close(ticker, calendar).reindex(trading)
        return close.pct_change(fill_method=None)

    market = market_close.reindex(trading).pct_change(fill_method=None)
    cols = {}
    for ticker in tickers:
        cols[(ticker, "r")] = ret(ticker)
        cols[(ticker, "m")] = market
        sector = SECTOR_OF.get(ticker)
        peers = [ret(p) for p in sorted(sector_members(sector) - {ticker})] if sector else []
        peers = [p for p in peers if p.notna().any()]
        cols[(ticker, "s")] = (
            pd.concat(peers, axis=1).mean(axis=1) if peers else pd.Series(np.nan, index=trading)
        )
    panel = pd.DataFrame(cols).reindex(trading)
    return panel.replace([np.inf, -np.inf], np.nan)


# ---------------------------------------------------------------------------
# eventos
# ---------------------------------------------------------------------------


def day_zero(published_at: pd.Series, calendar: pd.DatetimeIndex) -> pd.Series:
    """Posição no calendário do primeiro pregão na data da notícia (Brasília) ou depois."""
    local = pd.to_datetime(published_at, utc=True).dt.tz_convert("America/Sao_Paulo")
    dates = pd.DatetimeIndex(local.dt.date.astype("datetime64[ns]"))
    return pd.Series(calendar.searchsorted(dates), index=published_at.index)


def _mode(values: pd.Series):
    values = values.dropna()
    return values.mode().iloc[0] if len(values) else None


def cluster_events(news: pd.DataFrame, gap: int = CLUSTER_GAP) -> pd.DataFrame:
    """Agrupa notícias seguidas da mesma empresa num evento, datado pela primeira.

    ``news`` precisa das colunas ``ticker``, ``pos`` (dia 0 no calendário), ``tipo``, ``efeito`` e
    ``title_clean``. Uma notícia a até ``gap`` pregões da anterior entra no mesmo evento.
    """
    events = []
    for ticker, g in news.sort_values(["ticker", "pos"]).groupby("ticker"):
        cluster: list = []
        for row in g.itertuples():
            if cluster and row.pos - cluster[-1].pos > gap:
                events.append(_make_event(ticker, cluster))
                cluster = []
            cluster.append(row)
        if cluster:
            events.append(_make_event(ticker, cluster))
    return pd.DataFrame(events)


def _make_event(ticker: str, rows: list) -> dict:
    frame = pd.DataFrame(rows)
    return {
        "ticker": ticker,
        "pos": int(frame.pos.min()),
        "n_noticias": len(frame),
        "tipo": _mode(frame.tipo),
        "efeito": _mode(frame.efeito),
        "titulo": frame.sort_values("pos").title_clean.iloc[0],
        "origem_manual": bool((frame.fonte_rotulo == "manual").any())
        if "fonte_rotulo" in frame
        else False,
    }


def abnormal_returns(panel: pd.DataFrame, ticker: str, pos: int) -> dict | None:
    """Retornos anormais acumulados (CAR) e padronizados (SCAR) de um evento, ou None se faltar dado."""
    est_lo, est_hi = pos + ESTIMATION[0], pos + ESTIMATION[1]
    if est_lo < 0 or pos + max(hi for _, hi in WINDOWS.values()) >= len(panel):
        return None
    data = panel[ticker]
    use_sector = data["s"].notna().sum() > 0
    factors = ["m", "s"] if use_sector else ["m"]
    est = data.iloc[est_lo : est_hi + 1].dropna(subset=["r", *factors])
    if len(est) < MIN_ESTIMATION:
        return None
    X = np.column_stack([np.ones(len(est)), est[factors].to_numpy()])
    coef, *_ = np.linalg.lstsq(X, est["r"].to_numpy(), rcond=None)
    sigma = np.std(est["r"].to_numpy() - X @ coef, ddof=X.shape[1])
    out = {"sigma": sigma, "beta_m": coef[1]}
    for name, (lo, hi) in WINDOWS.items():
        win = data.iloc[pos + lo : pos + hi + 1]
        if win[["r", *factors]].isna().any().any():
            return None
        Xw = np.column_stack([np.ones(len(win)), win[factors].to_numpy()])
        car = float((win["r"].to_numpy() - Xw @ coef).sum())
        out[f"CAR {name}"] = car
        out[f"SCAR {name}"] = car / (sigma * math.sqrt(len(win)))
    return out


# ---------------------------------------------------------------------------
# testes
# ---------------------------------------------------------------------------


def t_test(values: pd.Series) -> tuple[float, float]:
    """Média e p-valor bicaudal (aproximação normal) da média ser zero."""
    from scipy import stats

    values = values.dropna()
    if len(values) < 2:
        return float("nan"), float("nan")
    t = values.mean() / (values.std(ddof=1) / math.sqrt(len(values)))
    return float(t), float(2 * stats.t.sf(abs(t), df=len(values) - 1))


def bh_adjust(pvalues: pd.Series) -> pd.Series:
    """Benjamini-Hochberg: p-valores ajustados para comparações múltiplas."""
    p = pvalues.dropna().sort_values()
    m = len(p)
    adjusted = (p * m / np.arange(1, m + 1)).iloc[::-1].cummin().iloc[::-1].clip(upper=1)
    return adjusted.reindex(pvalues.index)


def placebo_magnitude(
    panel: pd.DataFrame, events: pd.DataFrame, n_draws: int = 500, seed: int = 0
) -> tuple[float, float, float]:
    """|SCAR| médio dos eventos contra o de dias sorteados sem evento (mesmas empresas).

    Devolve (observado, média do placebo, p-valor unilateral: fração dos sorteios com |SCAR| médio
    maior ou igual ao observado).
    """
    rng = np.random.default_rng(seed)
    col = f"SCAR {MAIN_WINDOW}"
    observed = events[col].abs().mean()
    busy = {(t, p + d) for t, p in zip(events.ticker, events.pos) for d in range(-5, 6)}
    candidates = {}
    # Dias sorteados só dentro do período dos eventos, como os próprios eventos.
    lo, hi = int(events.pos.min()), int(min(events.pos.max(), len(panel) - 6))
    for ticker in events.ticker.unique():
        candidates[ticker] = [p for p in range(lo, hi) if (ticker, p) not in busy]
    cache: dict = {}
    means = []
    for _ in range(n_draws):
        values = []
        for ticker in events.ticker:
            pos = int(rng.choice(candidates[ticker]))
            if (ticker, pos) not in cache:
                cache[(ticker, pos)] = abnormal_returns(panel, ticker, pos)
            res = cache[(ticker, pos)]
            if res is not None:
                values.append(abs(res[col]))
        means.append(np.mean(values))
    means = np.array(means)
    return float(observed), float(means.mean()), float((means >= observed).mean())


def group_table(events: pd.DataFrame, by: str | None) -> pd.DataFrame:
    rows = []
    groups = [("todos", events)] if by is None else list(events.groupby(by))
    for name, g in groups:
        t, p = t_test(g[f"SCAR {MAIN_WINDOW}"])
        tpre, ppre = t_test(g["SCAR [-5,-1]"])
        rows.append(
            {
                "grupo": name,
                "eventos": len(g),
                f"CAR médio {MAIN_WINDOW}": g[f"CAR {MAIN_WINDOW}"].mean(),
                "CAR médio [0,+5]": g["CAR [0,+5]"].mean(),
                "t": t,
                "p": p,
                "p antes [-5,-1]": ppre,
            }
        )
    return pd.DataFrame(rows)


def signed_table(events: pd.DataFrame) -> pd.DataFrame:
    """Retorno com sinal: positivo quando a ação andou na direção do efeito anotado/previsto."""
    signed = events[events.efeito.isin(SIGN)].copy()
    s = signed.efeito.map(SIGN)
    signed["sCAR"] = signed[f"CAR {MAIN_WINDOW}"] * s
    signed["sSCAR"] = signed[f"SCAR {MAIN_WINDOW}"] * s
    signed["sCAR5"] = signed["CAR [0,+5]"] * s
    rows = []
    for name, g in [("todos", signed), *signed.groupby("tipo")]:
        t, p = t_test(g.sSCAR)
        rows.append(
            {
                "grupo": name,
                "eventos": len(g),
                f"CAR com sinal {MAIN_WINDOW}": g.sCAR.mean(),
                "CAR com sinal [0,+5]": g.sCAR5.mean(),
                "acertos de direção": (g.sCAR > 0).mean(),
                "t": t,
                "p": p,
            }
        )
    return pd.DataFrame(rows)


def company_table(events: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for ticker, g in events.groupby("ticker"):
        signed = g[g.efeito.isin(SIGN)]
        s_scar = signed[f"SCAR {MAIN_WINDOW}"] * signed.efeito.map(SIGN)
        _, p_signed = t_test(s_scar)
        rows.append(
            {
                "empresa": ticker,
                "eventos": len(g),
                f"CAR médio {MAIN_WINDOW}": g[f"CAR {MAIN_WINDOW}"].mean(),
                "|SCAR| médio": g[f"SCAR {MAIN_WINDOW}"].abs().mean(),
                "eventos com efeito boa/ruim": len(signed),
                "CAR com sinal": (signed[f"CAR {MAIN_WINDOW}"] * signed.efeito.map(SIGN)).mean(),
                "p (com sinal)": p_signed,
            }
        )
    table = pd.DataFrame(rows)
    enough = table["eventos com efeito boa/ruim"] >= MIN_EVENTS_VERDICT
    table["p ajustado (BH)"] = bh_adjust(table["p (com sinal)"].where(enough))
    table["veredito"] = np.select(
        [~enough, table["p ajustado (BH)"] < 0.10],
        ["inconclusivo (poucos eventos)", "reage"],
        "sem evidência",
    )
    return table.sort_values("eventos", ascending=False)


# ---------------------------------------------------------------------------
# execução
# ---------------------------------------------------------------------------


def load_news(predictions_db: Path = PREDICTIONS_DB, live_only: bool = False) -> pd.DataFrame:
    pred = pd.read_sql("SELECT * FROM predictions", sqlite3.connect(predictions_db))
    news = pred[(pred.kind == "env") & (pred.ambiental == "sim") & (pred.empresa == "sim")].copy()
    if live_only:
        news = news[
            pd.to_datetime(news.published_at, utc=True) >= pd.Timestamp("2026-05-09", tz="UTC")
        ]
    return news


def build_events(
    news: pd.DataFrame, calendar: pd.DatetimeIndex, panel: pd.DataFrame
) -> pd.DataFrame:
    news = news.assign(pos=day_zero(news.published_at, calendar).to_numpy())
    events = cluster_events(news)
    rows = []
    for ev in events.itertuples(index=False):
        res = abnormal_returns(panel, ev.ticker, ev.pos)
        if res is not None:
            rows.append({**ev._asdict(), "data": calendar[ev.pos].date(), **res})
    return pd.DataFrame(rows)


def _pct(v):
    return "—" if pd.isna(v) else f"{v:+.2%}"


def _fmt(table: pd.DataFrame) -> str:
    out = table.copy()
    for col in out.columns:
        if col.startswith(("CAR", "|SCAR")):
            out[col] = out[col].map(_pct if col.startswith("CAR") else (lambda v: f"{v:.2f}"))
        elif col in ("t",):
            out[col] = out[col].map(lambda v: f"{v:.2f}")
        elif col == "p" or col.startswith("p "):
            out[col] = out[col].map(lambda v: "—" if pd.isna(v) else f"{v:.3f}")
        elif col == "acertos de direção":
            out[col] = out[col].map(lambda v: f"{v:.0%}")
    return out.to_markdown(index=False)


def report(events: pd.DataFrame, panel: pd.DataFrame, title: str) -> str:
    obs, plac, p_plac = placebo_magnitude(panel, events)
    top = events.reindex(
        events[f"CAR {MAIN_WINDOW}"].abs().sort_values(ascending=False).index
    ).head(10)
    top = top[["data", "ticker", "tipo", "efeito", f"CAR {MAIN_WINDOW}", "titulo"]]
    return "\n".join(
        [
            f"## {title}",
            "",
            f"{len(events)} eventos ({events.n_noticias.sum()} notícias) em {events.ticker.nunique()} empresas, "
            f"de {min(events.data):%d/%m/%Y} a {max(events.data):%d/%m/%Y}.",
            "",
            "### A ação se mexe mais que o normal?",
            "",
            f"|SCAR {MAIN_WINDOW}| médio nos eventos: **{obs:.2f}**, contra **{plac:.2f}** em dias sorteados "
            f"sem notícia ambiental (p = {p_plac:.3f}, 500 sorteios). Um |SCAR| perto de 0,8 é o "
            "esperado para um dia comum.",
            "",
            "### Retorno anormal médio, sem considerar a direção da notícia",
            "",
            _fmt(
                pd.concat(
                    [
                        group_table(events, None),
                        group_table(events, "efeito"),
                        group_table(events, "tipo"),
                    ]
                )
            ),
            "",
            "### A ação andou na direção do efeito previsto?",
            "",
            "Retorno com sinal: o CAR multiplicado por +1 quando o efeito é bom e por -1 quando é ruim "
            "(eventos neutros ficam de fora). Positivo significa que a ação andou na direção prevista.",
            "",
            _fmt(signed_table(events)),
            "",
            "### Por empresa",
            "",
            f"Veredito só com {MIN_EVENTS_VERDICT} ou mais eventos de efeito bom ou ruim; p ajustado "
            "por Benjamini-Hochberg entre as empresas, com corte de 10%.",
            "",
            _fmt(company_table(events)),
            "",
            "### Os 10 maiores movimentos",
            "",
            _fmt(top.rename(columns={"titulo": "primeira notícia"})),
            "",
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.parse_args()
    tickers = sorted(SECTOR_OF) + ["EALT4"]
    panel = returns_panel(tickers, read_calendar())
    calendar = panel.index  # só pregões

    events = build_events(load_news(), calendar, panel)
    events.to_csv(EVENTS_CSV, index=False)
    live = build_events(load_news(live_only=True), calendar, panel)
    text = "\n".join(
        [
            "# Estudo de evento: notícias ambientais e preço das ações",
            "",
            report(events, panel, "Busca ambiental, nov/2025 a out/2026"),
            report(live, panel, "Checagem: só a partir de 09/05/2026 (período da coleta diária)"),
        ]
    )
    REPORT.write_text(text, encoding="utf-8")
    print(text)
    print(f"eventos: {EVENTS_CSV}")


if __name__ == "__main__":
    main()

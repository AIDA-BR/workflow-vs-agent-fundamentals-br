import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import event_study as es  # noqa: E402

CAL = pd.bdate_range("2026-01-01", periods=300)


def test_day_zero_usa_a_data_de_brasilia_e_pula_fim_de_semana():
    published = pd.Series(
        [
            "2026-01-07T08:00:00+00:00",  # quarta 05:00 em Brasília
            "2026-01-08T01:30:00+00:00",  # quarta 22:30 em Brasília
            "2026-01-10T12:00:00+00:00",  # sábado
        ]
    )
    pos = es.day_zero(published, CAL)
    assert [CAL[p].strftime("%Y-%m-%d") for p in pos] == ["2026-01-07", "2026-01-07", "2026-01-12"]


def news(rows):
    return pd.DataFrame(rows, columns=["ticker", "pos", "tipo", "efeito", "title_clean"])


def test_cluster_junta_noticias_seguidas_e_separa_distantes():
    df = news(
        [
            ("VALE3", 10, "incidente_sancao", "ruim", "a"),
            ("VALE3", 12, "incidente_sancao", "ruim", "b"),
            ("VALE3", 15, "licenciamento", "boa", "c"),  # a 3 pregões da anterior: mesmo evento
            ("VALE3", 19, "esg", "neutra", "d"),  # a 4 pregões: evento novo
            ("PETR4", 12, "licenciamento", "boa", "e"),
        ]
    )
    ev = es.cluster_events(df).sort_values(["ticker", "pos"]).reset_index(drop=True)
    assert list(zip(ev.ticker, ev.pos, ev.n_noticias)) == [
        ("PETR4", 12, 1),
        ("VALE3", 10, 3),
        ("VALE3", 19, 1),
    ]
    assert ev.loc[1, "tipo"] == "incidente_sancao" and ev.loc[1, "titulo"] == "a"


def panel_with_jump(jump=0.05, pos=200, seed=0):
    rng = np.random.default_rng(seed)
    m = rng.normal(0, 0.01, len(CAL))
    s = rng.normal(0, 0.01, len(CAL))
    r = 0.0002 + 1.2 * m + 0.5 * s + rng.normal(0, 0.005, len(CAL))
    r[pos] += jump
    cols = pd.MultiIndex.from_tuples([("X", "r"), ("X", "m"), ("X", "s")])
    return pd.DataFrame(np.column_stack([r, m, s]), index=CAL, columns=cols)


def test_abnormal_returns_recupera_o_salto_do_dia_do_evento():
    res = es.abnormal_returns(panel_with_jump(0.05), "X", 200)
    assert res["beta_m"] == pytest.approx(1.2, abs=0.15)
    assert res["CAR [0,0]"] == pytest.approx(0.05, abs=0.015)
    assert abs(res["CAR [-5,-1]"]) < 0.03
    assert res["SCAR [0,0]"] > 5


def test_abnormal_returns_none_sem_historico_suficiente():
    assert es.abnormal_returns(panel_with_jump(), "X", 50) is None
    assert es.abnormal_returns(panel_with_jump(), "X", len(CAL) - 3) is None


def test_bh_adjust():
    p = pd.Series([0.01, 0.04, 0.03, np.nan], index=list("abcd"))
    adj = es.bh_adjust(p)
    assert (
        adj["a"] == pytest.approx(0.03)
        and adj["b"] == pytest.approx(0.04)
        and adj["c"] == pytest.approx(0.04)
    )
    assert np.isnan(adj["d"])


def test_t_test_media_zero_tem_p_alto():
    rng = np.random.default_rng(1)
    _, p0 = es.t_test(pd.Series(rng.normal(0, 1, 200)))
    _, p1 = es.t_test(pd.Series(rng.normal(0.5, 1, 200)))
    assert p0 > 0.05 and p1 < 0.001


def test_returns_panel_ignora_dias_sem_mercado(monkeypatch):
    cal = pd.DatetimeIndex(["2026-08-14", "2026-08-16", "2026-08-17", "2026-08-18"])  # 16 é domingo
    closes = {
        "BOVA11": pd.Series([100.0, np.nan, 101.0, 102.01], index=cal),
        "X": pd.Series([10.0, np.nan, 11.0, 11.0], index=cal),
    }
    monkeypatch.setattr(
        es, "read_close", lambda t, c, qlib_dir=None: closes.get(t, pd.Series(dtype=float))
    )
    panel = es.returns_panel(["X"], cal)
    assert list(panel.index.strftime("%d")) == ["14", "17", "18"]
    assert panel[("X", "r")].iloc[1] == pytest.approx(0.10)
    assert panel[("X", "m")].iloc[2] == pytest.approx(0.01)

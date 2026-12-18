"""Testes do acumulado em janelas (netcdf_subset_tools.acumulado)."""
import numpy as np
import pandas as pd
import pytest
import xarray as xr

from netcdf_subset_tools import converter
from netcdf_subset_tools.acumulado import AcumuloError, acumular, convencao, duracao, rotulo

LAT = np.array([-20.0, -19.0])
LON = np.array([-45.0, -44.0, -43.0])


def _nc(path, valores, tempos, attrs=None, bnds=None):
    ds = xr.Dataset({"pr": (("time", "lat", "lon"), np.asarray(valores, "f4"), attrs or {})},
                    coords={"time": pd.to_datetime(tempos), "lat": LAT, "lon": LON})
    if bnds is not None:
        ds["time_bnds"] = (("time", "bnds"), pd.to_datetime(np.ravel(bnds)).values.reshape(-1, 2))
        ds["time"].attrs["bounds"] = "time_bnds"
    ds.to_netcdf(path)
    return path


def _campo(v):
    return np.full((2, 3), v, "f4")


def _ler(path):
    with xr.open_dataset(path) as ds:
        return ds.load()


def test_duracao_e_rotulo():
    assert duracao("24h") == pd.Timedelta(hours=24)
    assert duracao("1d") == pd.Timedelta(days=1)
    assert duracao("30min") == pd.Timedelta(minutes=30)
    assert rotulo(duracao("72h")) == "3d" and rotulo(duracao("24h")) == "24h"
    with pytest.raises(AcumuloError):
        duracao("ontem")


def test_convencao():
    assert convencao("kg m-2 s-1").tipo == "taxa"
    c = convencao("", {"unidade": "m", "tipo": "total"})
    assert (c.tipo, c.fator, c.unidade) == ("total", 1000.0, "mm")
    with pytest.raises(AcumuloError):
        convencao("")  # sem unidade e sem configuração


def test_total_horario_janelas_moveis(tmp_path):
    t = pd.date_range("2026-12-15T00", periods=49, freq="h")  # 00Z do dia 15 ao 00Z do dia 17
    vals = [_campo(0.001 * i) for i in range(49)]               # metros na hora que termina em t
    src = _nc(tmp_path / "eta.nc", vals, t)
    dst = tmp_path / "acc.nc"
    r = acumular(str(src), str(dst), "24h", inicio="2026-12-15T00", passo="6h",
                 cfg={"unidade": "m", "tipo": "total"})
    ds = _ler(dst)
    assert r["janelas"] == 5 and ds.pr.attrs["units"] == "mm"
    for k in range(5):
        ini = 6 * k
        esperado = sum(0.001 * i for i in range(ini + 1, ini + 25)) * 1000  # registros (ini, ini+24]
        np.testing.assert_allclose(ds.pr.values[k], esperado, rtol=1e-5)
        assert pd.Timestamp(ds.time_bnds.values[k, 0]) == t[ini]
        assert pd.Timestamp(ds.time.values[k]) == t[ini + 24]


def test_taxa_com_time_bnds(tmp_path):
    ini = pd.date_range("2026-12-18", periods=6, freq="D")
    bnds = np.stack([ini, ini + pd.Timedelta(days=1)], 1)
    vals = [_campo(1e-5 * (i + 1)) for i in range(6)]  # kg m-2 s-1, média do dia
    src = _nc(tmp_path / "oc.nc", vals, ini + pd.Timedelta(hours=12), {"units": "kg m-2 s-1"}, bnds)
    dst = tmp_path / "acc.nc"
    acumular(str(src), str(dst), "3d")
    ds = _ler(dst)
    np.testing.assert_allclose(ds.pr.values[0], (1 + 2 + 3) * 1e-5 * 86400, rtol=1e-5)
    np.testing.assert_allclose(ds.pr.values[1], (4 + 5 + 6) * 1e-5 * 86400, rtol=1e-5)


def test_acumulado_que_zera(tmp_path):
    # acumulado desde 00Z, de 6 em 6 h, 2 dias; chuva de 1 mm/6 h no dia 1 e 2 mm/6 h no dia 2
    t = pd.date_range("2026-12-15T06", periods=8, freq="6h")
    acc = [1, 2, 3, 4, 2, 4, 6, 8]
    src = _nc(tmp_path / "a.nc", [_campo(v) for v in acc], t, {"units": "mm"})
    dst = tmp_path / "acc.nc"
    acumular(str(src), str(dst), "12h", inicio="2026-12-15T00", cfg={"tipo": "acumulado", "zera": "24h"})
    ds = _ler(dst)
    np.testing.assert_allclose(ds.pr.values[:, 0, 0], [2, 2, 4, 4])


def test_janela_que_corta_registro(tmp_path):
    t = pd.date_range("2026-12-15T06", periods=8, freq="6h")
    src = _nc(tmp_path / "a.nc", [_campo(1) for _ in t], t, {"units": "mm"})
    with pytest.raises(AcumuloError, match="corta registros"):
        acumular(str(src), str(tmp_path / "x.nc"), "24h", inicio="2026-12-15T03")


def test_falta_de_dados_e_ausentes(tmp_path):
    t = pd.date_range("2026-12-15T01", periods=24, freq="h")
    vals = [_campo(1) for _ in t]
    vals[5][0, 0] = np.nan
    src = _nc(tmp_path / "a.nc", vals, t, {"units": "mm"})
    ds = _ler(acumular(str(src), str(tmp_path / "x.nc"), "12h", inicio="2026-12-15T00") and tmp_path / "x.nc")
    assert np.isnan(ds.pr.values[0, 0, 0]) and ds.pr.values[0, 0, 1] == 12
    with pytest.raises(AcumuloError, match="nenhuma janela"):
        acumular(str(src), str(tmp_path / "y.nc"), "48h")


def test_converter_acumular(tmp_path):
    t = pd.date_range("2026-12-15T00", periods=25, freq="h")
    src = _nc(tmp_path / "eta_pr.nc", [_campo(0.001) for _ in t], t)
    rc = converter.main([str(src), "--acumular", "24h", "--acum-unidade", "m", "--to", "csv", "-o", str(tmp_path)])
    assert rc == 0
    ds = _ler(tmp_path / "eta_pr_acum24h.nc")
    np.testing.assert_allclose(ds.pr.values[0], 24.0, rtol=1e-5)
    assert list(tmp_path.glob("eta_pr_acum24h*.csv"))

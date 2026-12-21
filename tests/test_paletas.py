"""Escalas de cores das figuras operacionais do SisMOM nos PNG."""
import numpy as np
import pandas as pd
import pytest
import xarray as xr

from netcdf_subset_tools import paletas, subset
from netcdf_subset_tools.subset import Field

pytest.importorskip("matplotlib")


def _nc(path, var, vals, attrs, gattrs, units=None):
    t = pd.date_range("2026-12-18T12", periods=1, freq="h")
    da = xr.DataArray(np.asarray(vals, "f4")[None], dims=("time", "lat", "lon"),
                      coords={"time": t, "lat": [-20.0, -19.0, -18.0], "lon": [-45.0, -44.0, -43.0]},
                      attrs=dict(attrs, **({"units": units} if units else {})))
    ds = da.to_dataset(name=var)
    ds.attrs.update(gattrs)
    ds.to_netcdf(path)
    return str(path)


ETA = {"source_id": "ETA-4p4p1", "table_id": "1hr", "realm": "atmos land"}
BESM = {"source_id": "BESM-3p0", "table_id": "day", "realm": "atmos"}
MOM = {"source_id": "MOM-6", "table_id": "Ohr", "realm": "ocean"}


def test_escalas_bem_formadas():
    for nome, e in paletas.ESCALAS.items():
        assert len(e.cores) == len(e.niveis) + 1, nome
        assert list(e.niveis) == sorted(e.niveis), nome


@pytest.mark.parametrize("var,g,units,esperada", [
    ("tas", ETA, None, "eta_tas"), ("pr", ETA, None, "eta_pr"), ("psl", ETA, None, "eta_psl"),
    ("sfcWind", ETA, None, "eta_vento10m"), ("huss", BESM, None, "besm_huss"),
    ("pr", BESM, None, "besm_pr"), ("so", MOM, "psu", "so"), ("thetao", MOM, "degC", "mom_thetao"),
    ("thetao", dict(BESM, table_id="Oday", realm="ocean"), "degC", "besm_thetao"),
    ("ua", ETA, None, None),
])
def test_escolha(tmp_path, var, g, units, esperada):
    f = Field(_nc(tmp_path / "a.nc", var, np.ones((3, 3)), {"long_name": var}, g, units))
    try:
        e = paletas.escolher(f)
        assert (e is None) if esperada is None else (e is paletas.ESCALAS[esperada])
    finally:
        f.ds.close()


def test_png_com_escala_operacional(tmp_path):
    src = _nc(tmp_path / "eta_tas.nc", "tas", np.full((3, 3), 300.0), {"long_name": "Shelter Temperature"}, ETA)
    out = subset.convert(src, ["png", "pnggeo"], str(tmp_path))
    assert any(p.endswith(".png") for p in out)
    from PIL import Image
    geo = [p for p in out if p.endswith("_geo.png")][0]
    rgb = np.asarray(Image.open(geo).convert("RGB"))[0, 0]
    # 300 K = 26,85 °C: faixa 26-28 da escala do Eta (#ff6e00)
    assert tuple(rgb) == (0xff, 0x6e, 0x00)


def test_paleta_auto(tmp_path, monkeypatch):
    monkeypatch.setattr(subset, "PALETAS_OPERACIONAIS", False)
    f = Field(_nc(tmp_path / "a.nc", "tas", np.ones((3, 3)), {}, ETA))
    try:
        assert subset._escala(f) is None
    finally:
        f.ds.close()


@pytest.mark.parametrize("operacional", [True, False])
def test_png_interpolado(tmp_path, monkeypatch, operacional):
    monkeypatch.setattr(subset, "PNG_INTERPOLADO", True)
    monkeypatch.setattr(subset, "PALETAS_OPERACIONAIS", operacional)
    vals = np.array([[295.0, 298.0, 301.0], [296.0, np.nan, 303.0], [297.0, 300.0, 305.0]])
    src = _nc(tmp_path / "eta_tas.nc", "tas", vals, {"long_name": "Shelter Temperature"}, ETA)
    out = subset.convert(src, ["png"], str(tmp_path))
    assert len(out) == 1 and out[0].endswith(".png")
    from PIL import Image
    assert Image.open(out[0]).size[0] > 500

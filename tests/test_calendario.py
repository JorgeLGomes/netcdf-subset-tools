"""Conversões de arquivos com calendário não padrão (ex.: 360_day do Eta-HadGEM2-ES)."""
import os
import warnings

import netCDF4
import numpy as np
import pytest

from netcdf_subset_tools import convert
from netcdf_subset_tools.acumulado import AcumuloError, acumular
from netcdf_subset_tools.subset import Field


def _nc(path, calendario):
    nc = netCDF4.Dataset(path, "w")
    nc.createDimension("time", 3)
    nc.createDimension("lat", 4)
    nc.createDimension("lon", 5)
    t = nc.createVariable("time", "f8", ("time",))
    t.units, t.calendar = "minutes since 2071-02-28", calendario
    t[:] = np.arange(3) * 1440
    la = nc.createVariable("lat", "f8", ("lat",))
    la.units, la[:] = "degrees_north", np.linspace(-25, -22, 4)
    lo = nc.createVariable("lon", "f8", ("lon",))
    lo.units, lo[:] = "degrees_east", np.linspace(-48, -44, 5)
    v = nc.createVariable("pr", "f4", ("time", "lat", "lon"))
    v.units, v[:] = "mm/dia", np.arange(60, dtype="f4").reshape(3, 4, 5)
    nc.close()
    return str(path)


def test_field_360_day(tmp_path):
    f = Field(_nc(tmp_path / "a.nc", "360_day"))
    try:
        assert f.calendar == "360_day" and not f.fixed
        assert [f.time_label(i) for i in range(3)] == ["2071022800", "2071022900", "2071023000"]
    finally:
        f.ds.close()


def test_csv_tem_coluna_de_tempo_com_30_de_fevereiro(tmp_path):
    (out,) = convert(_nc(tmp_path / "a.nc", "360_day"), ["csv"], out_dir=str(tmp_path / "o"))
    linhas = [ln for ln in open(out, encoding="utf-8") if not ln.startswith("#")]
    assert linhas[0].startswith("time,lat,lon,pr")
    assert linhas[-1].startswith("2071-02-30T00:00:00,")


def test_tif_com_data_no_nome(tmp_path):
    pytest.importorskip("rasterio")
    out = convert(_nc(tmp_path / "a.nc", "360_day"), ["tif"], out_dir=str(tmp_path / "o"))
    assert [os.path.basename(p) for p in out][-1] == "a_2071023000.tif"


def test_grads_avisa_do_calendario(tmp_path):
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        ctl = convert(_nc(tmp_path / "a.nc", "360_day"), ["grads"], out_dir=str(tmp_path / "o"))[0]
    assert any("360_day" in str(x.message) for x in w)
    texto = open(ctl, encoding="utf-8").read()
    assert "calendário 360_day" in texto and "tdef 3 linear 00:00Z28FEB2071 1dy" in texto


def test_grads_365_dias(tmp_path):
    ctl = convert(_nc(tmp_path / "a.nc", "noleap"), ["grads"], out_dir=str(tmp_path / "o"))[0]
    assert "365_day_calendar" in open(ctl, encoding="utf-8").read()


def test_padrao_continua_pandas(tmp_path):
    f = Field(_nc(tmp_path / "a.nc", "standard"))
    try:
        assert f.calendar == "standard" and f.time_label(2) == "2071030200"
    finally:
        f.ds.close()


def test_acumulado_recusa_360_day(tmp_path):
    with pytest.raises(AcumuloError, match="360_day"):
        acumular(_nc(tmp_path / "a.nc", "360_day"), str(tmp_path / "b.nc"), "24h",
                 cfg={"tipo": "taxa"})

"""Testes offline: gera um NetCDF4 sintético com o mesmo layout do Eta e compara
o recorte da API (caminho rápido via byte ranges) com a leitura direta."""
import numpy as np
import pandas as pd
import fsspec
import pytest
import xarray as xr

from app import catalog, reader


@pytest.fixture(autouse=True)
def local_fs(monkeypatch):
    fs = fsspec.filesystem("file")
    monkeypatch.setattr(catalog, "filesystem", lambda: fs)
    monkeypatch.setattr(reader, "filesystem", lambda: fs)
    reader._meta_cache.clear()


def make_file(path, shuffle, levels=False):
    t = pd.date_range("2026-12-15", periods=12, freq="6h")
    lat = np.arange(-30, -10.01, 0.5)
    lon = np.arange(-60, -40.01, 0.5)
    rng = np.random.default_rng(0)
    dims = ("time", "lev", "lat", "lon") if levels else ("time", "lat", "lon")
    shape = (len(t), 3, len(lat), len(lon)) if levels else (len(t), len(lat), len(lon))
    coords = {"time": t, "lat": lat, "lon": lon}
    if levels:
        coords["lev"] = ("lev", [850.0, 500.0, 200.0], {"units": "hPa"})
    data = rng.normal(280, 5, shape).astype("float32")
    data[0, ..., 0, 0] = 1e20
    ds = xr.Dataset({"tas": (dims, data, {"units": "K"})}, coords=coords)
    chunks = (1, 1, len(lat), len(lon)) if levels else (1, len(lat), len(lon))
    ds.to_netcdf(path, engine="netcdf4", encoding={"tas": {
        "zlib": True, "complevel": 4, "shuffle": shuffle, "chunksizes": chunks,
        "_FillValue": np.float32(1e20)}, "time": {"units": "hours since 1950-1-1"}})
    return ds


@pytest.mark.parametrize("shuffle", [False, True])
@pytest.mark.parametrize("levels", [False, True])
def test_subset_matches(tmp_path, shuffle, levels):
    src = tmp_path / "src.nc"
    ds = make_file(src, shuffle, levels)
    meta = reader.load_meta(str(src), "tas")
    assert meta.fast_path
    sel = reader.build_selection(
        meta, lat_min=-25, lat_max=-20, lon_min=300, lon_max=-50,  # 300 -> -60
        start=pd.Timestamp("2026-12-15T06"), end=pd.Timestamp("2026-12-17"), time_step=2,
        levels=[500, 850] if levels else None,
    )
    out = tmp_path / "out.nc"
    reader.write_subset(meta, sel, str(out), "teste")
    got = xr.open_dataset(out)
    exp = ds.tas.sel(lat=slice(-25, -20), lon=slice(-60, -50),
                     time=slice("2026-12-15T06", "2026-12-17T00")).isel(time=slice(None, None, 2))
    if levels:
        exp = exp.sel(lev=[850.0, 500.0])
    np.testing.assert_array_equal(got.tas.values, exp.values)
    assert (got.time.values == exp.time.values).all()
    assert got.tas.attrs["units"] == "K"


def test_out_of_domain(tmp_path):
    src = tmp_path / "src.nc"
    make_file(src, False)
    meta = reader.load_meta(str(src), "tas")
    with pytest.raises(reader.SelectionError):
        reader.build_selection(meta, lat_min=10, lat_max=20)


def test_tiny_box_gets_nearest_point(tmp_path):
    src = tmp_path / "src.nc"
    make_file(src, False)
    meta = reader.load_meta(str(src), "tas")
    sel = reader.build_selection(meta, lat_min=-23.1, lat_max=-23.1, lon_min=-46.6, lon_max=-46.6)
    assert sel.shape[1:] == (1, 1)

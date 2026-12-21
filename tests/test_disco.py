"""Leitura direta do disco do INPE (pasta local que espelha o servidor do SisMOM)."""
import os

import numpy as np
import pytest
import xarray as xr

from netcdf_subset_tools import subset
from netcdf_subset_tools.subset import PACKAGE_SOURCES, SubsetError, load_sources

RUN = "2026122100"
NOME = f"tas_1hr_ETA-4p4p1_dcppB-forecast_s{RUN}-r1i1p1f1_gr_{RUN}-2026122200.nc"


@pytest.fixture(autouse=True)
def _limpo(monkeypatch, tmp_path):
    monkeypatch.delenv("SISMOM_DISCO", raising=False)
    monkeypatch.setattr(subset, "_DISCO_ESCOLHIDO", None)
    monkeypatch.setattr(subset, "_LENTOS", set())
    monkeypatch.setitem(subset.CACHE, "on", False)
    yield


@pytest.fixture
def espelho(tmp_path):
    """Pasta com a árvore do servidor: {run}/regional/eta/<arquivo CMIP>."""
    raiz = tmp_path / "sismom_forecast"
    pasta = raiz / RUN / "regional" / "eta"
    pasta.mkdir(parents=True)
    (raiz / "2026122000").mkdir()
    (raiz / "leiame.txt").write_text("x")
    t = np.arange(25, dtype="f8")
    lat = np.arange(-30, -10, 0.5)
    lon = np.arange(-60, -40, 0.5)
    dados = np.random.default_rng(0).normal(290, 5, (t.size, lat.size, lon.size)).astype("f4")
    ds = xr.Dataset({"tas": (("time", "lat", "lon"), dados, {"units": "K", "long_name": "Temperatura"})},
                    coords={"time": ("time", t, {"units": f"hours since 2026-12-21 00:00", "axis": "T"}),
                            "lat": ("lat", lat, {"units": "degrees_north"}),
                            "lon": ("lon", lon, {"units": "degrees_east"})})
    ds.to_netcdf(pasta / NOME, engine="netcdf4",
                 encoding={"tas": {"zlib": True, "chunksizes": (1, 20, 20)}})
    return raiz, ds


def test_pacote_traz_os_dois_caminhos_do_sismom():
    s = load_sources(PACKAGE_SOURCES)
    for f in s.values():
        assert f.disco == ["/pesq/dados/sismom/SisMOM/sismom_forecast",
                           "/dados/sismom/SisMOM/sismom_forecast"]


def test_primeira_pasta_que_existe(tmp_path):
    a, b = tmp_path / "cluster", tmp_path / "servidora"
    b.mkdir()
    assert subset.disco_raiz([str(a), str(b)]) == str(b)
    a.mkdir()
    assert subset.disco_raiz([str(a), str(b)]) == str(a)
    assert subset.disco_raiz([str(tmp_path / "x")]) is None


def test_escolha_e_desligamento(tmp_path, monkeypatch):
    monkeypatch.setenv("SISMOM_DISCO", str(tmp_path))
    assert subset.disco_raiz(["/pesq/dados/nao"]) == str(tmp_path)
    assert subset.disco_raiz([]) is None  # fonte sem disco (outro servidor) não usa
    subset.usar_disco("nenhum")
    assert subset.disco_raiz([str(tmp_path)]) is None
    subset.usar_disco(str(tmp_path / "nao_existe"))
    with pytest.raises(SubsetError, match="não existe"):
        subset.disco_raiz(["/x"])


def test_fonte_de_outro_servidor_nao_herda_disco(tmp_path):
    p = tmp_path / "f.yaml"
    p.write_text("sources:\n  meu:\n    base_url: https://outro.exemplo/\n    path: '{run}/'\n"
                 "  eta:\n    description: igual\n", encoding="utf-8")
    s = load_sources(str(p))
    assert s["meu"].disco == []
    assert s["eta"].disco  # só mudou a descrição: continua com o disco do SisMOM


def test_lista_e_arquivos_do_disco(espelho):
    raiz, _ = espelho
    subset.usar_disco(str(raiz))
    eta = load_sources(PACKAGE_SOURCES)["eta"]
    assert eta.runs() == ["2026122000", RUN]
    fs = eta.files(RUN)
    assert len(fs) == 1
    fe = fs[0]
    assert fe.url == str(raiz / RUN / "regional" / "eta" / NOME)
    assert fe.remote == eta.run_url(RUN) + NOME and fe.remote.startswith("https://")
    assert fe.size.endswith("K")
    assert eta.latest_run() == RUN  # 2026122000 está vazia no disco


def test_rodada_fora_do_disco_vai_ao_servidor(espelho):
    raiz, _ = espelho
    subset.usar_disco(str(raiz))
    eta = load_sources(PACKAGE_SOURCES)["eta"]
    assert eta.run_path("2025010100") == eta.run_url("2025010100")
    assert eta.run_path(RUN).startswith(str(raiz))


def test_leitura_de_trechos(espelho):
    raiz, _ = espelho
    p = str(raiz / RUN / "regional" / "eta" / NOME)
    raw = open(p, "rb").read()
    partes = subset._fetch_ranges(p, [0, 100, 5000], [8, 300, 5001], 4)
    assert partes == [raw[0:8], raw[100:300], raw[5000:5001]]
    with pytest.raises(SubsetError, match="truncado"):
        subset._fetch_ranges(p, [len(raw) - 2], [len(raw) + 10], 1)


def test_disco_lento_le_do_servidor(espelho, monkeypatch):
    raiz, _ = espelho
    subset.usar_disco(str(raiz))
    fe = load_sources(PACKAGE_SOURCES)["eta"].files(RUN)[0]
    assert subset.usable_url(fe) == fe.url
    monkeypatch.setattr(subset, "responde", lambda caminho, espera=None: False)
    msgs = []
    assert subset.usable_url(fe, msgs.append) == fe.remote
    assert "não respondeu" in msgs[0]


def test_responde_marca_arquivo_lento(tmp_path, monkeypatch):
    p = tmp_path / "a.nc"
    p.write_bytes(b"\x89HDF")
    assert subset.responde(str(p), espera=5)
    subset._LENTOS.add(str(p))
    assert not subset.responde(str(p), espera=5)
    assert subset.responde(str(p), espera=0)  # 0 = espera sempre


def test_recorte_lido_do_disco(espelho, tmp_path, monkeypatch):
    raiz, ds = espelho
    monkeypatch.setattr(subset, "_FS", None)
    monkeypatch.setattr(subset, "filesystem", lambda *a, **k: pytest.fail("usou a rede"))
    out = tmp_path / "saida.nc"
    rc = subset.main(["--disco", str(raiz), "--source", "eta", "--run", RUN, "--var", "tas",
                      "--bbox", "-50", "-25", "-45", "-20", "--start", "2026-12-21T03",
                      "--end", "2026-12-21T09", "-o", str(out), "-q", "--no-cache"])
    assert rc == 0
    got = xr.open_dataset(out)
    exp = ds.tas.sel(lat=slice(-25, -20), lon=slice(-50, -45)).isel(time=slice(3, 10))
    np.testing.assert_array_equal(got.tas.values, exp.values)
    assert os.environ.get("HDF5_USE_FILE_LOCKING") == "FALSE"


def test_log_diz_que_le_do_disco(espelho, capsys):
    raiz, _ = espelho
    subset.main(["--disco", str(raiz), "--source", "eta", "--run", RUN, "--var", "tas",
                 "--bbox", "-50", "-25", "-45", "-20", "--dry-run", "--no-cache"])
    err = capsys.readouterr().err
    assert "a ler do disco" in err and "do servidor" not in err


def test_numeros_em_var_sao_coordenadas_perdidas(espelho, capsys):
    raiz, _ = espelho
    with pytest.raises(SystemExit):
        subset.main(["--disco", str(raiz), "--source", "eta", "--run", RUN,
                     "--var", "tas", "-48", "-25", "-44", "-21"])
    assert "parecem coordenadas" in capsys.readouterr().err

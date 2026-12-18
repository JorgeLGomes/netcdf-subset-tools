"""Fontes do usuário somadas às do pacote (load_sources)."""
import pytest

from netcdf_subset_tools import subset
from netcdf_subset_tools.subset import PACKAGE_SOURCES, SubsetError, load_sources


def _yaml(tmp_path, texto):
    p = tmp_path / "fontes.yaml"
    p.write_text(texto, encoding="utf-8")
    return str(p)


def test_pacote_sozinho():
    s = load_sources(PACKAGE_SOURCES)
    assert {"eta", "besm-atmos", "besm-ocean", "mom-regional"} <= set(s)


def test_fonte_nova_soma_e_herda_defaults(tmp_path):
    s = load_sources(_yaml(tmp_path, "sources:\n  wrf:\n    path: '{run}/regional/wrf/'\n"))
    pacote = load_sources(PACKAGE_SOURCES)
    assert set(pacote) < set(s) and "wrf" in s
    assert s["wrf"].base_url == pacote["eta"].base_url  # herdou o servidor do pacote
    assert s["wrf"].filename_regex == pacote["eta"].filename_regex


def test_ajuste_campo_a_campo(tmp_path):
    s = load_sources(_yaml(tmp_path, "sources:\n  eta:\n    base_url: https://espelho.exemplo/sismom/\n"))
    pacote = load_sources(PACKAGE_SOURCES)
    assert s["eta"].base_url == "https://espelho.exemplo/sismom/"
    assert s["eta"].path == pacote["eta"].path
    assert s["eta"].acumulacao == pacote["eta"].acumulacao


def test_defaults_do_usuario_so_nas_fontes_dele(tmp_path):
    texto = "defaults:\n  base_url: https://espelho.exemplo/\nsources:\n  eta:\n    description: espelho\n"
    s = load_sources(_yaml(tmp_path, texto))
    pacote = load_sources(PACKAGE_SOURCES)
    assert s["eta"].base_url == "https://espelho.exemplo/"
    assert s["besm-atmos"].base_url == pacote["besm-atmos"].base_url


def test_remover_e_substituir(tmp_path):
    s = load_sources(_yaml(tmp_path, "sources:\n  besm-ocean: null\n"))
    assert "besm-ocean" not in s and "eta" in s
    texto = ("substituir: true\ndefaults:\n  base_url: https://x.exemplo/\n"
             "  filename_regex: '^(?P<variable>[^_]+)_(?P<table>[^_]+)\\.nc$'\n"
             "sources:\n  so:\n    path: '{run}/'\n")
    assert set(load_sources(_yaml(tmp_path, texto))) == {"so"}


def test_fonte_nova_incompleta(tmp_path):
    texto = "substituir: true\nsources:\n  x:\n    path: a/\n"
    with pytest.raises(SubsetError, match="sem base_url"):
        load_sources(_yaml(tmp_path, texto))

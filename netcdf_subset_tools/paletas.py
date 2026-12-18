"""Escalas de cores das figuras operacionais do SisMOM (CPTEC/INPE).

Níveis e cores tirados das barras de cores das figuras publicadas em
https://ftp1.cptec.inpe.br/pesquisa/SisMOM/sismom_fig/sismom_oper/ (rodada 2026121800).
Cada escala tem N níveis e N + 1 cores: a primeira vale abaixo do primeiro nível e a
última acima do último (os triângulos da barra), como no `set clevs`/`set ccols` do GrADS.

Os PNG mostram as unidades dessas figuras (°C, hPa, mm, g/kg); os dados dos outros
formatos não mudam.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Escala:
    nome: str
    niveis: tuple
    cores: tuple
    unidade: str
    fator: float = 1.0
    soma: float = 0.0
    fundo: str = "white"  # cor do valor ausente (ex.: terra numa variável de oceano)

    def __post_init__(self):
        assert len(self.cores) == len(self.niveis) + 1, self.nome

    def converter(self, a):
        return np.asarray(a, dtype="f8") * self.fator + self.soma


def _r(a, b, p):
    n = int(round((b - a) / p))
    return tuple(round(a + i * p, 6) for i in range(n + 1))


def _c(s):
    return tuple("#" + x for x in s.split())


# BESM atmosfera (mesma paleta de 23 cores em várias variáveis)
_BESM23 = _c("550087 410f96 2d1ea5 394bbb 4678d2 529be6 5fbefa 87d7fc aff0ff bbf7de c8ffbe affaa5 "
             "96f58c 73f278 50f050 b4d755 f0be5a f2a541 f58c28 fa6e1e ff5014 ff2e0a ff0c00")
# salinidade (BESM oceano e MOM regional)
_SAL = _c("0000ff 003dff 0079ff 00b6ff 00f3ff 1df5d8 42eaa7 67de76 8bd246 a8d42b c0e01f d9ec13 "
          "f1f807 fff600 ffe100 ffcc00 ffb600 ff9d00 ff7600 ff4f00 ff2700 ff0000")

ESCALAS = {
    "eta_pr": Escala(
        "Precipitação", (0.2,) + _r(1, 14, 1),
        _c("ffffff ccffff 99ccff 66b2ff 3399ff 0080ff 009966 00cc00 99ff33 ffff00 ffcc00 ff9900 "
           "ff6600 ff3300 ff0000 990000"), "mm/h", 1000.0),
    "pr_acum": Escala(
        "Precipitação acumulada", (1, 2, 4, 6, 8, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70,
                                   75, 80, 90, 100, 150),
        _c("ffffff e6ffff ccffff b2e6ff 99ccff 80bfff 66b2ff 3399ff 0080ff 009999 009966 00b400 "
           "00cc00 66ff33 99ff33 ffff00 ffe600 ffcc00 ffb200 ff9900 ff8000 ff6600 ff3300 ff0000"), "mm"),
    "eta_psl": Escala(
        "Pressão ao nível do mar", _r(980, 1036, 4),
        _c("142d78 1e4baa 2d6ec8 4b96dc 78beeb aadceb cdebe1 ebf5dc fffae1 fff0b4 ffd778 faaf50 "
           "eb7d37 d24b2d aa2328 b40000"), "hPa"),
    "eta_tas": Escala(
        "Temperatura a 2 m", _r(-8, 40, 2),
        _c("7800a0 6900be 5500dc 0064ff 008cff 00b4ff 00dcff 00ffff 00ffd2 00ff5a 50ff00 96ff00 "
           "dcff00 fff000 ffdc00 ffc800 ffaa00 ff8c00 ff6e00 ff5000 ff2800 f00000 c80000 b40000 "
           "820000 500000"), "°C", 1.0, -273.15),
    "eta_vento10m": Escala(
        "Vento a 10 m", _r(0, 20, 2),
        _c("2850b4 1e78dc 14aae6 14beaa 28c864 8cdc28 dce61e ffbe14 ff780a f03214 be1432 780064"), "m/s"),
    "besm_huss": Escala(
        "Umidade específica a 2 m", _r(1, 16, 1) + _r(18, 28, 2), _BESM23, "g/kg", 1000.0),
    "besm_pr": Escala(
        "Precipitação", (0.5, 1) + _r(2, 42, 2), ("#ffffff",) + _BESM23, "mm/dia"),
    "besm_tas": Escala("Temperatura a 2 m", _r(-8, 34, 2), _BESM23, "°C", 1.0, -273.15),
    "besm_saldo_rad": Escala("Saldo de radiação SW+LW à superfície", _r(10, 220, 10), _BESM23, "W/m²"),
    "besm_vento10m": Escala("Vento a 10 m", (0, 0.5) + _r(1, 14, 1), _BESM23[3:20], "m/s"),
    "so": Escala("Salinidade", _r(30, 40, 0.5), _SAL, "psu"),
    "besm_thetao": Escala(
        "Temperatura potencial", _r(-5, 33, 1),
        _c("ffffff a000c8 9000ce 8000d5 7100db 5910e5 4023f0 2636fb 1851ff 0e71ff 0590ff 00a6f6 "
           "00b3e5 00c0d4 00c9c2 00ccaf 00cf9c 00d385 00d658 00d92c 00dc00 33df10 65e220 98e52f "
           "b2e332 c9e032 dfdd32 e6d331 e6c42f e6b62e e8a82c eb9a2b ee8b29 f17b2a f46530 f74e37 "
           "f93940 f62656 f3136c f00082"), "°C"),
    "mom_thetao": Escala(
        "Temperatura potencial", _r(17, 29, 0.5),
        _c("ffffff a000c8 8700d2 6e00dc 461eee 1e3cff 0f6eff 00a0ff 00b4e4 00c8c8 00cdaa 00d28c "
           "00d746 00dc00 50e119 a0e632 c3e132 e6dc32 e6c630 e6af2d eb992b f08228 f55f32 fa3c3c "
           "f51e5f f00082"), "°C"),
    "vel_corrente": Escala(
        "Velocidade da corrente", _r(0.2, 1.0, 0.05),
        _c("0000ff 004bff 0096ff 00e1ff 00e9d2 00c387 009e3c 0f8700 5aad00 a5d200 f0f800 ffea00 "
           "ffcf00 ffb500 ff9200 ff6100 ff3100 ff0000"), "m/s"),
    "eta_vento850": Escala(
        "Vento em 850 hPa", (10, 15, 20, 25, 30, 35, 40, 50, 55, 60, 70),
        _c("ffffff f0f000 a0e632 00dc00 3cc83c 00c8c8 00a0ff 1e3cff 143cc8 2850be 1432a0 051482"), "m/s"),
}


def _attr(f, k):
    return str(f.ds.attrs.get(k, "") or "")


def escolher(f) -> Escala | None:
    """Escala operacional para o campo (Field do subset), ou None (usa a escala automática)."""
    n = f.name.lower()
    fonte = _attr(f, "source_id").upper()
    tabela = _attr(f, "table_id")
    units = (f.units or "").strip()
    acum = "janelas" in str(f.ds[f.name].attrs.get("cell_methods", "")) if f.name in f.ds else False
    eta, besm, mom = fonte.startswith("ETA"), fonte.startswith("BESM"), fonte.startswith("MOM")
    oceano = mom or tabela.startswith("O") or "ocean" in _attr(f, "realm")
    if n in ("pr", "prc", "prge", "prl") and acum:
        return ESCALAS["pr_acum"]
    if eta:
        if n in ("pr", "prc", "prge") and not units:
            return ESCALAS["eta_pr"] if tabela == "1hr" else None
        if n == "psl":
            return ESCALAS["eta_psl"]
        if n == "tas":
            return ESCALAS["eta_tas"]
        if n == "sfcwind":
            return ESCALAS["eta_vento10m"]
        return None
    if besm and not oceano:
        if n == "huss":
            return ESCALAS["besm_huss"]
        if n in ("pr", "prc") and tabela == "day":
            return ESCALAS["besm_pr"]
        if n == "tas":
            return ESCALAS["besm_tas"]
        return None
    if oceano and (besm or mom):
        if n in ("so", "sos"):
            return ESCALAS["so"]
        if n in ("thetao", "tos"):
            return ESCALAS["mom_thetao" if mom else "besm_thetao"]
        if n == "pr" and units == "kg m-2 s-1":
            return Escala("Precipitação", ESCALAS["besm_pr"].niveis, ESCALAS["besm_pr"].cores, "mm/dia",
                          86400.0)
    return None


def cmap_norm(e: Escala):
    """ListedColormap + BoundaryNorm do matplotlib, com as cores de fora nos extremos."""
    import matplotlib.colors as mc
    cmap = mc.ListedColormap(list(e.cores[1:-1])).with_extremes(
        under=e.cores[0], over=e.cores[-1], bad=(0, 0, 0, 0))
    return cmap, mc.BoundaryNorm(list(e.niveis), cmap.N)

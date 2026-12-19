"""Campos acumulados em janelas de tempo (ex.: precipitação em 24 h, a cada 6 h).

Cada janela tem duração fixa; os inícios vão de `inicio` em `inicio` + `passo`, ...
A soma é feita em fluxo: cada tempo do recorte é lido uma vez e somado às janelas
abertas que o contêm, e cada janela é gravada assim que termina. A memória fica em
um campo 2D por nível para cada janela aberta (uma só quando passo = duração).

O que cada valor do arquivo representa vem das unidades ou, quando o arquivo não as
traz, da configuração da fonte (bloco `acumulacao` do sources.yaml):

    total      quantidade no intervalo de cada registro (m, mm, kg m-2)
    taxa       taxa média no intervalo (kg m-2 s-1, mm s-1, mm h-1, mm/day)
    acumulado  soma que cresce desde o último zeramento (a cada `zera`, ex.: 24h)

O intervalo de cada registro vem de time_bnds, se houver; senão, vale o intervalo entre
registros, terminando no horário do registro. Água (precipitação, neve, evaporação)
sai em mm (= kg m-2).
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass

import numpy as np
import pandas as pd


class AcumuloError(Exception):
    pass


def duracao(v) -> pd.Timedelta:
    """'24h', '6h', '1d', '30min', '90m' -> Timedelta."""
    if isinstance(v, pd.Timedelta):
        return v
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(min|m|h|d)\s*", str(v).lower())
    if not m:
        raise AcumuloError(f"duração inválida: {v!r} (use, por exemplo, 24h, 6h, 1d ou 30min)")
    n = float(m.group(1).replace(",", "."))
    td = pd.Timedelta(minutes=n) if m.group(2) in ("min", "m") else (
        pd.Timedelta(hours=n) if m.group(2) == "h" else pd.Timedelta(days=n))
    if td <= pd.Timedelta(0):
        raise AcumuloError(f"duração deve ser positiva: {v!r}")
    return td


def rotulo(td: pd.Timedelta) -> str:
    """Timedelta -> '24h', '3d', '30min' (para nomes de arquivo e atributos)."""
    s = int(td.total_seconds())
    if s % 86400 == 0 and s >= 86400 * 2:
        return f"{s // 86400}d"
    if s % 3600 == 0:
        return f"{s // 3600}h"
    return f"{s // 60}min"


@dataclass
class Convencao:
    tipo: str          # total, taxa ou acumulado
    fator: float       # multiplica o valor para chegar à unidade de saída
    por_segundo: bool  # taxa: o fator vale por segundo (multiplica pela duração do intervalo)
    unidade: str       # unidade de saída
    zera: pd.Timedelta | None = None  # acumulado: período do zeramento (a partir de 00Z)


# unidade -> (tipo, fator para mm, por segundo?)
_AGUA = {
    "m": ("total", 1000.0, False), "meters": ("total", 1000.0, False), "metre": ("total", 1000.0, False),
    "meter": ("total", 1000.0, False), "m of water equivalent": ("total", 1000.0, False),
    "mm": ("total", 1.0, False), "kg m-2": ("total", 1.0, False), "kg/m2": ("total", 1.0, False),
    "kg m**-2": ("total", 1.0, False), "kg m^-2": ("total", 1.0, False),
    "kg m-2 s-1": ("taxa", 1.0, True), "kg/m2/s": ("taxa", 1.0, True), "kg m**-2 s**-1": ("taxa", 1.0, True),
    "kg m^-2 s^-1": ("taxa", 1.0, True), "mm s-1": ("taxa", 1.0, True), "mm/s": ("taxa", 1.0, True),
    "m s-1": ("taxa", 1000.0, True), "m/s": ("taxa", 1000.0, True),
    "mm h-1": ("taxa", 1 / 3600, True), "mm/h": ("taxa", 1 / 3600, True), "mm hr-1": ("taxa", 1 / 3600, True),
    "mm d-1": ("taxa", 1 / 86400, True), "mm/day": ("taxa", 1 / 86400, True), "mm day-1": ("taxa", 1 / 86400, True),
    "mm/d": ("taxa", 1 / 86400, True),
}


def convencao(units: str, cfg: dict | None = None) -> Convencao:
    """Convenção a partir da unidade do arquivo e/ou da configuração da fonte.
    cfg: {'unidade': 'm', 'tipo': 'total'|'taxa'|'acumulado', 'zera': '24h'}."""
    cfg = dict(cfg or {})
    u = str(cfg.get("unidade") or units or "").strip().lower()
    u = re.sub(r"\s+", " ", u)
    if u in _AGUA:
        tipo, fator, ps = _AGUA[u]
        saida = "mm"
    elif u.endswith((" s-1", "/s", " s**-1", " s^-1")) and cfg.get("tipo") in (None, "taxa"):
        tipo, fator, ps = "taxa", 1.0, True  # outra taxa por segundo: soma no tempo, unidade sem s-1
        saida = re.sub(r"(\s+s-1|/s|\s+s\*\*-1|\s+s\^-1)$", "", u)
    elif u and cfg.get("tipo") in ("total", "acumulado"):
        tipo, fator, ps, saida = cfg["tipo"], 1.0, False, u
    else:
        raise AcumuloError(
            f"não sei o que os valores representam (unidade {units!r}). Informe --acum-unidade "
            "(ex.: m, mm, 'kg m-2 s-1') ou cadastre a variável no bloco acumulacao da fonte")
    tipo = cfg.get("tipo") or tipo
    if tipo not in ("total", "taxa", "acumulado"):
        raise AcumuloError(f"tipo de acumulação inválido: {tipo!r} (total, taxa ou acumulado)")
    if tipo == "taxa" and not ps:
        raise AcumuloError(f"unidade {u!r} não é uma taxa")
    zera = duracao(cfg["zera"]) if tipo == "acumulado" and cfg.get("zera") else None
    if tipo == "acumulado" and zera is None:
        raise AcumuloError("tipo acumulado precisa de 'zera' (ex.: 24h)")
    return Convencao(tipo, fator, ps and tipo == "taxa", saida, zera)


def _intervalos(f, ds) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """(início, fim] de cada registro: time_bnds, se houver; senão, termina no horário."""
    t = f.times
    bname = ds[f.tdim].attrs.get("bounds") if f.tdim in ds else None
    if bname and bname in ds and ds[bname].shape == (len(t), 2):
        b = pd.to_datetime(np.asarray(ds[bname].values).ravel()).values.reshape(-1, 2)
        return [(pd.Timestamp(x[0]), pd.Timestamp(x[1])) for x in b]
    if len(t) < 2:
        raise AcumuloError("só um horário no recorte: não dá para saber o intervalo de cada registro")
    dif = np.diff(t.values).astype("timedelta64[s]").astype(int)
    passo = pd.Timedelta(seconds=int(np.median(dif)))
    return [(x - passo, x) for x in t]


def acumular(src: str, dst: str, dur, inicio=None, passo=None, cfg: dict | None = None,
             var: str | None = None, fim=None, complevel: int = 4, log=None) -> dict:
    """Grava em dst um NetCDF com a soma de src em janelas de `dur`, começando em `inicio`
    (padrão: início dos dados) e avançando de `passo` (padrão: `dur`). Devolve um resumo."""
    import netCDF4
    from .subset import ConvertError, Field

    log = log or (lambda *a: None)
    dur = duracao(dur)
    passo = duracao(passo) if passo else dur
    try:
        f = Field(src, var)
    except ConvertError as e:
        raise AcumuloError(str(e))
    try:
        if f.times is None or f.fixed:
            raise AcumuloError(f"{f.name} não tem eixo de tempo")
        if f.calendar not in ("standard", "gregorian", "proleptic_gregorian"):
            raise AcumuloError(f"acumulado ainda não suporta o calendário {f.calendar}")
        conv = convencao(f.units, cfg)
        ivs = _intervalos(f, f.ds)
        t0, t1 = min(a for a, _ in ivs), max(b for _, b in ivs)
        w0 = pd.Timestamp(inicio) if inicio is not None else t0
        fim_max = min(t1, pd.Timestamp(fim)) if fim is not None else t1
        janelas = []
        w = w0
        while w + dur <= fim_max:
            janelas.append(w)
            w += passo
        if not janelas:
            raise AcumuloError(f"nenhuma janela de {rotulo(dur)} cabe entre {w0:%Y-%m-%d %H:%M} e "
                               f"{fim_max:%Y-%m-%d %H:%M} (dados de {t0:%Y-%m-%d %H:%M} a {t1:%Y-%m-%d %H:%M})")
        if w0 < t0:
            raise AcumuloError(f"início {w0:%Y-%m-%d %H:%M} antes dos dados ({t0:%Y-%m-%d %H:%M})")
        # cada registro precisa cair inteiro dentro ou fora de cada janela
        bordas = sorted({x for w in janelas for x in (w, w + dur)})
        for a, b in ivs:
            for x in bordas:
                if a < x < b:
                    dt = rotulo(b - a)
                    raise AcumuloError(
                        f"a janela de {rotulo(dur)} com início {w0:%Y-%m-%d %H:%M} e passo {rotulo(passo)} "
                        f"corta registros de {dt} (ex.: {a:%Y-%m-%d %H:%M} a {b:%Y-%m-%d %H:%M}). "
                        f"Use duração, passo e início múltiplos de {dt} e alinhados aos dados")

        ny, nx, nz = f.lat.size, f.lon.size, f.nz
        fill = np.float32(1e20)
        os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
        part = dst + ".part"
        out = netCDF4.Dataset(part, "w", format="NETCDF4")
        try:
            out.createDimension("time", None)
            out.createDimension("bnds", 2)
            if f.has_z:
                out.createDimension("lev", nz)
            out.createDimension("lat", ny)
            out.createDimension("lon", nx)
            base = f"hours since {w0:%Y-%m-%d %H:%M:%S}"
            tv = out.createVariable("time", "f8", ("time",))
            tv.setncatts({"units": base, "calendar": "standard", "standard_name": "time", "axis": "T",
                          "bounds": "time_bnds", "long_name": "fim da janela de acumulação"})
            tb = out.createVariable("time_bnds", "f8", ("time", "bnds"))
            tb.setncatts({"units": base, "calendar": "standard"})
            la = out.createVariable("lat", "f8", ("lat",))
            la.setncatts({"units": "degrees_north", "standard_name": "latitude", "axis": "Y"})
            la[:] = f.lat
            lo = out.createVariable("lon", "f8", ("lon",))
            lo.setncatts({"units": "degrees_east", "standard_name": "longitude", "axis": "X"})
            lo[:] = f.lon
            dims = ("time",) + (("lev",) if f.has_z else ()) + ("lat", "lon")
            if f.has_z:
                lv = out.createVariable("lev", "f8", ("lev",))
                zattrs = {k: v for k, v in f.ds[f.zdim].attrs.items() if k not in ("_FillValue", "bounds")}
                lv.setncatts({**zattrs, "axis": "Z"})
                lv[:] = f.levels
            v = out.createVariable(f.name, "f4", dims, zlib=complevel > 0, complevel=max(complevel, 1),
                                   fill_value=fill, chunksizes=(1,) * (len(dims) - 2) + (ny, nx))
            ln = f.long_name
            v.setncatts({
                "long_name": f"{ln}, acumulado em {rotulo(dur)}",
                "units": conv.unidade,
                "cell_methods": f"time: sum (janelas de {rotulo(dur)}, a cada {rotulo(passo)})",
                "acumulacao_origem": f"unidade original {f.units or '(sem unidade)'}, tipo {conv.tipo}"
                                     + (f", zera a cada {rotulo(conv.zera)}" if conv.zera else ""),
            })
            if f.name in ("pr", "prc", "prsn", "prge", "prl") or "precip" in ln.lower():
                v.standard_name = "precipitation_amount"
            for k, val in f.ds.attrs.items():
                if k not in ("history",):
                    try:
                        out.setncattr(k, val)
                    except (TypeError, ValueError):
                        pass
            out.setncattr("history", (str(f.ds.attrs.get("history", "")) + "\n" if f.ds.attrs.get("history") else "")
                          + f"acumulado em janelas de {rotulo(dur)} a cada {rotulo(passo)} a partir de "
                          f"{w0:%Y-%m-%dT%H:%MZ} por netcdf_subset_tools")

            abertas: dict[int, np.ndarray] = {}   # índice da janela -> soma (nz, ny, nx)
            cobertura: dict[int, float] = {}      # segundos somados
            prox = 0                              # próxima janela a abrir
            gravadas, incompletas = 0, 0
            anterior = None                       # acumulado: valor anterior (para tirar a diferença)
            for it, (a, b) in enumerate(ivs):
                while prox < len(janelas) and janelas[prox] <= a:
                    if janelas[prox] + dur > a:   # ainda dá para cobrir
                        abertas[prox] = np.zeros((nz, ny, nx), dtype="f8")
                        cobertura[prox] = 0.0
                    prox += 1
                alvo = [k for k in abertas if janelas[k] <= a and b <= janelas[k] + dur]
                if alvo or conv.tipo == "acumulado":
                    campo = np.stack([np.asarray(f.data[it, iz], dtype="f8") for iz in range(nz)])
                    seg = (b - a).total_seconds()
                    conhecido = True
                    if conv.tipo == "acumulado":
                        if _zerou(a, b, conv.zera):
                            inc = campo
                        elif anterior is not None:
                            inc = campo - anterior
                        else:  # primeiro registro no meio do período: incremento desconhecido
                            inc, conhecido = None, False
                        anterior = campo
                        campo = inc
                    if conhecido:
                        q = campo * conv.fator * (seg if conv.por_segundo else 1.0)
                        for k in alvo:
                            abertas[k] += q
                            cobertura[k] += seg
                for k in [k for k in abertas if janelas[k] + dur <= b]:
                    soma = abertas.pop(k)
                    cob = cobertura.pop(k)
                    if abs(cob - dur.total_seconds()) > 1:
                        incompletas += 1
                        continue
                    i = gravadas
                    ini, fim_j = janelas[k], janelas[k] + dur
                    tv[i] = (fim_j - w0).total_seconds() / 3600
                    tb[i, :] = [(ini - w0).total_seconds() / 3600, (fim_j - w0).total_seconds() / 3600]
                    soma = np.where(np.isfinite(soma), soma, fill).astype("f4")
                    v[i] = soma if f.has_z else soma[0]
                    gravadas += 1
            incompletas += len(abertas)
        finally:
            out.close()
        if gravadas == 0:
            os.remove(part)
            raise AcumuloError("nenhuma janela completa: os dados não cobrem nenhuma janela inteira")
        os.replace(part, dst)
        if incompletas:
            log(f"  aviso: {incompletas} janela(s) sem dados para o período inteiro foram deixadas de fora")
        return {"janelas": gravadas, "incompletas": incompletas, "unidade": conv.unidade, "tipo": conv.tipo,
                "duracao": rotulo(dur), "passo": rotulo(passo), "inicio": w0}
    finally:
        f.ds.close()


def _zerou(a: pd.Timestamp, b: pd.Timestamp, zera: pd.Timedelta) -> bool:
    """Se o acumulado zerou no início deste registro (zeramentos a cada `zera`, a partir de 00Z)."""
    dia = a.normalize()
    s = (a - dia).total_seconds() % zera.total_seconds()
    return math.isclose(s, 0.0, abs_tol=1.0)

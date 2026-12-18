#!/usr/bin/env python3
"""Recorta por área (e período/nível) os NetCDF do modelo Eta (SisMOM/CPTEC) direto do FTP.

Lê só os blocos necessários via HTTP Range, sem baixar o arquivo inteiro, e grava
um NetCDF4 com o recorte. Mesma lógica da eta-subset-api, sem servidor.

Exemplos:
    # listar rodadas e variáveis
    python eta_subset.py --list-runs
    python eta_subset.py --run 2026121500 --list-vars
    python eta_subset.py --run 2026121500 --var ta --info

    # temperatura a 2 m sobre SP nas primeiras 24 h
    python eta_subset.py --run 2026121500 --var tas --bbox -48 -25 -44 -21 \
        --start 2026-12-15T00 --end 2026-12-16T00

    # várias variáveis, níveis de pressão, rodada mais recente
    python eta_subset.py --var ta ua va --levels 850 500 --bbox -50 -25 -40 -15 \
        --start 2026-12-20 --end 2026-12-21 -o saida/

Dependências: pip install numpy pandas h5py netCDF4 fsspec aiohttp
"""
from __future__ import annotations

import argparse
import html
import os
import re
import sys
import time
import zlib
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import product

import fsspec
import h5py
import numpy as np
import pandas as pd

BASE_URL = "https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/"
MODEL_PATH = "regional/eta/"
LEVEL_DIMS = ("lev", "plev", "level")


class SubsetError(Exception):
    pass


# ------------------------------------------------------------------ rede ---

_FS = None


def filesystem(timeout: int = 120):
    """HTTPFileSystem; trust_env=True respeita HTTP(S)_PROXY do ambiente."""
    global _FS
    if _FS is None:
        import aiohttp

        _FS = fsspec.filesystem(
            "https",
            client_kwargs={"trust_env": True, "timeout": aiohttp.ClientTimeout(total=timeout)},
        )
    return _FS


def _get_text(url: str) -> str:
    try:
        return filesystem().cat_file(url).decode("utf-8", errors="replace")
    except FileNotFoundError:
        raise SubsetError(f"não encontrado: {url}")


# -------------------------------------------------------------- catálogo ---

RUN_RE = re.compile(r'href="(\d{10})/"')
ROW_RE = re.compile(
    r'href="(?P<name>[^"/]+\.nc)".*?indexcollastmod">\s*(?P<mod>[^<]*?)\s*<.*?'
    r'indexcolsize">\s*(?P<size>[^<]*?)\s*<',
    re.S,
)
NAME_RE = re.compile(r"^(?P<var>[A-Za-z0-9]+)_(?P<table>[A-Za-z0-9]+)_(?P<rest>.+)\.nc$")


def list_runs(base_url: str) -> list[str]:
    return sorted(set(RUN_RE.findall(_get_text(base_url))))


def list_files(base_url: str, run: str) -> dict[str, dict]:
    url = f"{base_url}{run}/{MODEL_PATH}"
    out = {}
    for m in ROW_RE.finditer(_get_text(url)):
        name = html.unescape(m.group("name"))
        nm = NAME_RE.match(name)
        if nm:
            out[nm.group("var")] = {
                "variable": nm.group("var"),
                "table": nm.group("table"),
                "size": m.group("size").strip(),
                "filename": name,
                "url": url + name,
            }
    return out


def latest_run(base_url: str) -> str:
    for run in reversed(list_runs(base_url)):
        try:
            if list_files(base_url, run):
                return run
        except SubsetError:
            continue
    raise SubsetError("nenhuma rodada com arquivos do Eta encontrada")


# ------------------------------------------------------------- metadados ---

@dataclass
class VarMeta:
    url: str
    name: str
    dims: tuple
    shape: tuple
    chunks: tuple
    dtype: np.dtype
    filters: list
    attrs: dict
    global_attrs: dict
    coords: dict
    coord_attrs: dict
    coord_dtypes: dict
    times: pd.DatetimeIndex | None
    chunk_index: dict  # offset lógico -> (byte_offset, size, filter_mask)

    @property
    def fast_path(self) -> bool:
        return set(self.filters) <= {"gzip", "shuffle", "fletcher32"} and all(
            m == 0 for _, _, m in self.chunk_index.values()
        )

    @property
    def fill_value(self):
        fv = self.attrs.get("_FillValue")
        return self.attrs.get("missing_value") if fv is None else fv


def _clean_attrs(attrs) -> dict:
    out = {}
    for k, v in attrs.items():
        if (k.startswith("_") and k != "_FillValue") or k in (
            "DIMENSION_LIST", "REFERENCE_LIST", "CLASS", "NAME"):
            continue
        if isinstance(v, bytes):
            v = v.decode("utf-8", errors="replace")
        elif isinstance(v, np.ndarray) and v.size == 1:
            v = v.item()
        elif isinstance(v, np.generic):
            v = v.item()
        out[k] = v
    return out


def _open_remote(url: str):
    return filesystem().open(url, mode="rb", block_size=2**20, cache_type="readahead")


def _filter_names(dset) -> list[str]:
    plist = dset.id.get_create_plist()
    names = {h5py.h5z.FILTER_DEFLATE: "gzip", h5py.h5z.FILTER_SHUFFLE: "shuffle",
             h5py.h5z.FILTER_FLETCHER32: "fletcher32"}
    return [names.get(plist.get_filter(i)[0], f"filter{plist.get_filter(i)[0]}")
            for i in range(plist.get_nfilters())]


def _chunk_index(dset) -> dict:
    idx = {}
    if dset.chunks is None:
        idx[(0,) * dset.ndim] = (dset.id.get_offset(), dset.id.get_storage_size(), 0)
        return idx
    try:
        dset.id.chunk_iter(lambda i: idx.__setitem__(
            tuple(i.chunk_offset), (i.byte_offset, i.size, i.filter_mask)))
    except (AttributeError, NotImplementedError):
        for n in range(dset.id.get_num_chunks()):
            i = dset.id.get_chunk_info(n)
            idx[tuple(i.chunk_offset)] = (i.byte_offset, i.size, i.filter_mask)
    return idx


def load_meta(url: str, variable: str) -> VarMeta:
    from xarray.coding.times import decode_cf_datetime

    with _open_remote(url) as f, h5py.File(f, "r") as h:
        if variable not in h:
            raise SubsetError(f"variável {variable} não está no arquivo")
        d = h[variable]
        dims = [dl[0].name.lstrip("/") if len(dl) else f"dim{i}" for i, dl in enumerate(d.dims)]
        coords, cattrs, cdtypes = {}, {}, {}
        for dim in dims:
            if dim in h:
                coords[dim] = h[dim][()]
                cattrs[dim] = _clean_attrs(h[dim].attrs)
                cdtypes[dim] = h[dim].dtype
        times = None
        if "time" in coords:
            ta = cattrs["time"]
            times = pd.DatetimeIndex(
                decode_cf_datetime(coords["time"], ta.get("units"), ta.get("calendar")))
        return VarMeta(
            url=url, name=variable, dims=tuple(dims), shape=d.shape,
            chunks=d.chunks or d.shape, dtype=d.dtype, filters=_filter_names(d),
            attrs=_clean_attrs(d.attrs), global_attrs=_clean_attrs(h.attrs),
            coords=coords, coord_attrs=cattrs, coord_dtypes=cdtypes, times=times,
            chunk_index=_chunk_index(d),
        )


# --------------------------------------------------------------- seleção ---

def _range_idx(values, lo, hi, name):
    if lo is None and hi is None:
        return np.arange(len(values))
    lo = -np.inf if lo is None else lo
    hi = np.inf if hi is None else hi
    if lo > hi:
        raise SubsetError(f"{name}: mínimo maior que máximo")
    idx = np.nonzero((values >= lo) & (values <= hi))[0]
    if idx.size == 0:  # caixa menor que a grade: ponto mais próximo do centro
        center = (lo + hi) / 2 if np.isfinite(lo) and np.isfinite(hi) else (
            lo if np.isfinite(lo) else hi)
        if center < values.min() - 0.5 or center > values.max() + 0.5:
            raise SubsetError(f"{name} fora do domínio ({values.min():.2f} a {values.max():.2f})")
        idx = np.array([int(np.abs(values - center).argmin())])
    return idx


def build_selection(meta, lat_min=None, lat_max=None, lon_min=None, lon_max=None,
                    start=None, end=None, step=1, levels=None) -> list[np.ndarray]:
    norm = lambda x: None if x is None else (x - 360.0 if x > 180.0 else x)
    lon_min, lon_max = norm(lon_min), norm(lon_max)
    out = []
    for dim, n in zip(meta.dims, meta.shape):
        if dim == "lat":
            out.append(_range_idx(meta.coords["lat"], lat_min, lat_max, "latitude"))
        elif dim == "lon":
            out.append(_range_idx(meta.coords["lon"], lon_min, lon_max, "longitude"))
        elif dim == "time":
            t, mask = meta.times, np.ones(n, bool)
            if start is not None:
                mask &= t >= start
            if end is not None:
                mask &= t <= end
            idx = np.nonzero(mask)[0][::max(1, step)]
            if idx.size == 0:
                raise SubsetError(f"nenhum tempo no intervalo; disponível {t[0]} a {t[-1]}")
            out.append(idx)
        elif dim in LEVEL_DIMS and levels:
            vals, idx = meta.coords[dim], []
            for lv in levels:
                hit = np.nonzero(np.isclose(vals, lv))[0]
                if hit.size == 0:
                    raise SubsetError(f"nível {lv:g} não existe; disponíveis: "
                                      + ", ".join(f"{v:g}" for v in vals))
                idx.append(hit[0])
            out.append(np.array(sorted(set(idx))))
        else:
            out.append(np.arange(n))
    return out


def needed_chunks(meta, sel) -> list[tuple]:
    per_dim = [sorted({int(i) // c * c for i in idx}) for idx, c in zip(sel, meta.chunks)]
    return [tuple(p) for p in product(*per_dim)]


# ------------------------------------------------------ leitura e escrita ---

def _decode_chunk(raw: bytes, meta) -> np.ndarray:
    data = raw
    for name in reversed(meta.filters):  # desfaz na ordem inversa da escrita
        if name == "gzip":
            data = zlib.decompress(data)
        elif name == "fletcher32":
            data = data[:-4]
        elif name == "shuffle":
            data = np.frombuffer(data, np.uint8).reshape(meta.dtype.itemsize, -1).T.tobytes()
    return np.frombuffer(data, dtype=meta.dtype).reshape(meta.chunks)


def _assign(var, outer, block):
    key = [slice(int(p[0]), int(p[-1]) + 1) if p.size and p[-1] - p[0] + 1 == p.size else p
           for p in outer]
    var[tuple(key)] = block


def write_subset(meta, sel, out_path, concurrency=16, batch=32, complevel=4, quiet=False):
    import netCDF4

    chunks = [c for c in needed_chunks(meta, sel) if c in meta.chunk_index]
    tmp = out_path + ".part"
    with netCDF4.Dataset(tmp, "w", format="NETCDF4") as nc:
        g = dict(meta.global_attrs)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        g["history"] = f"{stamp}: recorte gerado por eta_subset.py a partir de {meta.url}" + (
            f"\n{g['history']}" if "history" in g else "")
        g["source_url"] = meta.url
        nc.setncatts(g)

        for dim, idx in zip(meta.dims, sel):
            nc.createDimension(dim, len(idx))
            if dim in meta.coords:
                cv = nc.createVariable(dim, meta.coord_dtypes[dim].newbyteorder("="), (dim,))
                cv.setncatts({k: v for k, v in meta.coord_attrs[dim].items() if k != "_FillValue"})
                cv[:] = meta.coords[dim][idx]

        out_chunks = tuple(1 if d == "time" or d in LEVEL_DIMS else len(i)
                           for d, i in zip(meta.dims, sel))
        var = nc.createVariable(meta.name, meta.dtype.newbyteorder("="), meta.dims,
                                zlib=complevel > 0, complevel=max(1, complevel),
                                chunksizes=out_chunks, fill_value=meta.fill_value)
        var.setncatts({k: v for k, v in meta.attrs.items() if k != "_FillValue"})

        if meta.fast_path:
            fs, t0, done = filesystem(), time.time(), 0
            for b in range(0, len(chunks), batch):
                part = chunks[b:b + batch]
                starts = [meta.chunk_index[c][0] for c in part]
                ends = [s + meta.chunk_index[c][1] for s, c in zip(starts, part)]
                raws = fs.cat_ranges([meta.url] * len(part), starts, ends, batch_size=concurrency)
                for coff, raw in zip(part, raws):
                    if isinstance(raw, Exception):
                        raise raw
                    arr = _decode_chunk(raw, meta)
                    inner, outer = [], []
                    for idx, o, c in zip(sel, coff, meta.chunks):
                        m = (idx >= o) & (idx < o + c)
                        outer.append(np.nonzero(m)[0])
                        inner.append(idx[m] - o)
                    _assign(var, outer, arr[np.ix_(*inner)])
                done += sum(e - s for s, e in zip(starts, ends))
                if not quiet:
                    rate = done / 1e6 / max(time.time() - t0, 1e-6)
                    print(f"\r  {min(b + batch, len(chunks))}/{len(chunks)} blocos, "
                          f"{done/1e6:.0f} MB, {rate:.1f} MB/s", end="", file=sys.stderr)
            if not quiet:
                print(file=sys.stderr)
        else:  # filtro não suportado: caminho genérico via h5py
            with _open_remote(meta.url) as f, h5py.File(f, "r") as h:
                d, first, rest = h[meta.name], sel[0], sel[1:]
                sl = tuple(slice(int(i.min()), int(i.max()) + 1) for i in rest)
                for k, i in enumerate(first):
                    block = d[(int(i),) + sl]
                    if rest:
                        block = block[np.ix_(*[ix - ix.min() for ix in rest])]
                    var[(k,) + (slice(None),) * len(rest)] = block
    os.replace(tmp, out_path)


# ------------------------------------------------------------------- CLI ---

def parse_time(v: str | None):
    if not v:
        return None
    v = v.strip()
    try:
        if v.isdigit() and len(v) in (8, 10):
            return pd.Timestamp(datetime.strptime(v, "%Y%m%d%H" if len(v) == 10 else "%Y%m%d"))
        ts = pd.Timestamp(v)
        return ts.tz_convert("UTC").tz_localize(None) if ts.tzinfo else ts
    except ValueError:
        raise SubsetError(f"data inválida: {v!r} (use 2026-12-15T06, 2026121506 ou 2026-12-15)")


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Recorta NetCDF do Eta (SisMOM/CPTEC) direto do FTP, sem baixar o arquivo inteiro.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("Exemplos:")[1])
    p.add_argument("--run", default="latest", help="rodada AAAAMMDDHH ou 'latest' (padrão)")
    p.add_argument("--var", nargs="+", help="variável(is), ex.: tas pr ta")
    p.add_argument("--bbox", nargs=4, type=float, metavar=("LON_MIN", "LAT_MIN", "LON_MAX", "LAT_MAX"))
    p.add_argument("--lat", nargs=2, type=float, metavar=("MIN", "MAX"))
    p.add_argument("--lon", nargs=2, type=float, metavar=("MIN", "MAX"))
    p.add_argument("--point", nargs=2, type=float, metavar=("LON", "LAT"),
                   help="série no ponto de grade mais próximo")
    p.add_argument("--start", help="início UTC, inclusivo")
    p.add_argument("--end", help="fim UTC, inclusivo")
    p.add_argument("--step", type=int, default=1, help="1 a cada N passos de tempo")
    p.add_argument("--levels", nargs="+", type=float, help="níveis em hPa, ex.: 850 500")
    p.add_argument("-o", "--output", default=".", help="arquivo .nc (uma variável) ou pasta")
    p.add_argument("--max-gb", type=float, default=3.0,
                   help="aborta se precisar ler mais que isso do FTP (padrão 3; 0 = sem limite)")
    p.add_argument("--concurrency", type=int, default=16, help="requisições simultâneas")
    p.add_argument("--complevel", type=int, default=4, help="compressão da saída (0-9)")
    p.add_argument("--base-url", default=BASE_URL)
    p.add_argument("--list-runs", action="store_true", help="lista as rodadas e sai")
    p.add_argument("--list-vars", action="store_true", help="lista as variáveis da rodada e sai")
    p.add_argument("--info", action="store_true", help="mostra domínio/tempos/níveis e sai")
    p.add_argument("--dry-run", action="store_true", help="só estima o volume a ler")
    p.add_argument("-q", "--quiet", action="store_true")
    a = p.parse_args(argv)
    base = a.base_url.rstrip("/") + "/"
    log = (lambda *x: None) if a.quiet else (lambda *x: print(*x, file=sys.stderr))

    if a.list_runs:
        print("\n".join(list_runs(base)))
        return 0

    run = latest_run(base) if a.run == "latest" else a.run
    if not re.fullmatch(r"\d{10}", run):
        raise SubsetError("--run deve ser AAAAMMDDHH ou latest")
    files = list_files(base, run)
    if not files:
        raise SubsetError(f"rodada {run} sem arquivos do Eta")

    if a.list_vars:
        for f in sorted(files.values(), key=lambda f: f["variable"]):
            print(f"{f['variable']:8s} {f['table']:10s} {f['size']:>6s}  {f['filename']}")
        return 0
    if not a.var:
        p.error("informe --var (ou --list-vars para ver as opções)")

    lat_min = lat_max = lon_min = lon_max = None
    if a.bbox:
        lon_min, lat_min, lon_max, lat_max = a.bbox
    if a.lat:
        lat_min, lat_max = a.lat
    if a.lon:
        lon_min, lon_max = a.lon
    if a.point:
        lon_min = lon_max = a.point[0]
        lat_min = lat_max = a.point[1]
    start, end = parse_time(a.start), parse_time(a.end)

    single_file = len(a.var) == 1 and a.output.endswith(".nc")
    if not single_file:
        os.makedirs(a.output, exist_ok=True)

    for v in a.var:
        if v not in files:
            raise SubsetError(f"variável '{v}' não existe na rodada {run}. "
                              f"Disponíveis: {', '.join(sorted(files))}")
        log(f"[{v}] lendo metadados de {files[v]['filename']}")
        meta = load_meta(files[v]["url"], v)

        if a.info:
            print(f"{v}: {meta.attrs.get('long_name', '')} [{meta.attrs.get('units', '')}]")
            print("  dims:", dict(zip(meta.dims, meta.shape)), " chunks:", meta.chunks)
            for c in ("lat", "lon"):
                if c in meta.coords:
                    print(f"  {c}: {meta.coords[c].min():.3f} a {meta.coords[c].max():.3f}")
            if meta.times is not None:
                print(f"  tempo: {meta.times[0]} a {meta.times[-1]} ({len(meta.times)} passos)")
            for lv in LEVEL_DIMS:
                if lv in meta.coords:
                    print("  níveis:", " ".join(f"{x:g}" for x in meta.coords[lv]))
            continue

        sel = build_selection(meta, lat_min, lat_max, lon_min, lon_max, start, end, a.step, a.levels)
        chunks = needed_chunks(meta, sel)
        remote = sum(meta.chunk_index[c][1] for c in chunks if c in meta.chunk_index)
        log(f"[{v}] recorte {dict(zip(meta.dims, map(len, sel)))}: "
            f"{len(chunks)} blocos, {remote/1e6:.0f} MB a ler do FTP")
        if a.dry_run:
            continue
        if a.max_gb and remote > a.max_gb * 1e9:
            raise SubsetError(f"[{v}] precisaria ler {remote/1e9:.1f} GB (limite {a.max_gb} GB). "
                              "Reduza --start/--end, use --step/--levels ou aumente --max-gb.")

        if single_file:
            out = a.output
        else:
            name = f"{v}_{run}"
            if lat_min is not None or lon_min is not None:
                name += f"_lat{lat_min:g}_{lat_max:g}_lon{lon_min:g}_{lon_max:g}"
            if meta.times is not None:
                t = meta.times[sel[meta.dims.index("time")]]
                name += f"_{t[0]:%Y%m%d%H}-{t[-1]:%Y%m%d%H}"
            out = os.path.join(a.output, name + ".nc")
        t0 = time.time()
        write_subset(meta, sel, out, a.concurrency, complevel=a.complevel, quiet=a.quiet)
        log(f"[{v}] salvo em {out} ({os.path.getsize(out)/1e6:.2f} MB, {time.time()-t0:.0f} s)")
        print(out)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SubsetError as e:
        print(f"erro: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)

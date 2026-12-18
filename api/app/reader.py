"""Leitura parcial de NetCDF4/HDF5 remotos via HTTP Range e gravação do recorte.

Os arquivos do Eta (SisMOM) são NetCDF4 com chunks de (1, 1061, 1806) ou
(1, 1, 1061, 1806): cada chunk é um passo de tempo (e nível) do domínio inteiro.
Para recortar sem baixar o arquivo todo, a API:

1. lê só os metadados do HDF5 (coordenadas, atributos e índice de chunks);
2. escolhe os chunks que cruzam o recorte pedido (tempo, nível, lat, lon);
3. baixa esses chunks em paralelo com HTTP Range, descomprime (zlib/shuffle)
   e copia apenas a área pedida para o NetCDF de saída, lote a lote.
"""
from __future__ import annotations

import threading
import zlib
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone

import h5py
import numpy as np
import pandas as pd
from xarray.coding.times import decode_cf_datetime

from . import config
from .catalog import filesystem

SUPPORTED_FILTERS = {"gzip", "shuffle", "fletcher32"}


class SelectionError(ValueError):
    pass


class TooLarge(ValueError):
    pass


@dataclass
class VarMeta:
    url: str
    name: str
    dims: tuple[str, ...]
    shape: tuple[int, ...]
    chunks: tuple[int, ...]
    dtype: np.dtype
    filters: list[str]
    attrs: dict
    global_attrs: dict
    coords: dict[str, np.ndarray]          # valores crus (como no arquivo)
    coord_attrs: dict[str, dict]
    coord_dtypes: dict[str, np.dtype]
    times: pd.DatetimeIndex | None
    # índice de chunks: offset lógico -> (byte_offset, size, filter_mask)
    chunk_index: dict[tuple[int, ...], tuple[int, int, int]] = field(repr=False)

    @property
    def fast_path(self) -> bool:
        return set(self.filters) <= SUPPORTED_FILTERS and all(
            m == 0 for _, _, m in self.chunk_index.values()
        )


_meta_cache: "OrderedDict[str, VarMeta]" = OrderedDict()
_meta_lock = threading.Lock()
_url_locks: dict[str, threading.Lock] = {}


def _clean_attrs(attrs) -> dict:
    out = {}
    for k, v in attrs.items():
        if k.startswith("_") and k not in ("_FillValue",):
            continue
        if k in ("DIMENSION_LIST", "REFERENCE_LIST", "CLASS", "NAME"):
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


def _filter_names(dset: h5py.Dataset) -> list[str]:
    plist = dset.id.get_create_plist()
    names = []
    for i in range(plist.get_nfilters()):
        code = plist.get_filter(i)[0]
        names.append(
            {
                h5py.h5z.FILTER_DEFLATE: "gzip",
                h5py.h5z.FILTER_SHUFFLE: "shuffle",
                h5py.h5z.FILTER_FLETCHER32: "fletcher32",
            }.get(code, f"filter{code}")
        )
    return names  # na ordem de aplicação na escrita


def _chunk_index(dset: h5py.Dataset) -> dict:
    idx: dict = {}
    if dset.chunks is None:
        off = dset.id.get_offset()
        idx[(0,) * dset.ndim] = (off, dset.id.get_storage_size(), 0)
        return idx
    try:
        def cb(info):
            idx[tuple(info.chunk_offset)] = (info.byte_offset, info.size, info.filter_mask)

        dset.id.chunk_iter(cb)
    except (AttributeError, NotImplementedError):
        for i in range(dset.id.get_num_chunks()):
            info = dset.id.get_chunk_info(i)
            idx[tuple(info.chunk_offset)] = (info.byte_offset, info.size, info.filter_mask)
    return idx


def load_meta(url: str, variable: str) -> VarMeta:
    """Lê (e guarda em cache) metadados e índice de chunks de um arquivo remoto."""
    key = f"{url}#{variable}"
    with _meta_lock:
        if key in _meta_cache:
            _meta_cache.move_to_end(key)
            return _meta_cache[key]
        lock = _url_locks.setdefault(key, threading.Lock())
    with lock:
        with _meta_lock:
            if key in _meta_cache:
                return _meta_cache[key]
        with _open_remote(url) as f, h5py.File(f, "r") as h:
            if variable not in h:
                raise SelectionError(f"variável {variable} não encontrada no arquivo")
            d = h[variable]
            dims = []
            for i, dl in enumerate(d.dims):
                if len(dl):
                    dims.append(dl[0].name.lstrip("/"))
                else:
                    dims.append(f"dim{i}")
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
                    decode_cf_datetime(coords["time"], ta.get("units"), ta.get("calendar"))
                )
            meta = VarMeta(
                url=url,
                name=variable,
                dims=tuple(dims),
                shape=d.shape,
                chunks=d.chunks or d.shape,
                dtype=d.dtype,
                filters=_filter_names(d),
                attrs=_clean_attrs(d.attrs),
                global_attrs=_clean_attrs(h.attrs),
                coords=coords,
                coord_attrs=cattrs,
                coord_dtypes=cdtypes,
                times=times,
                chunk_index=_chunk_index(d),
            )
        with _meta_lock:
            _meta_cache[key] = meta
            while len(_meta_cache) > config.METADATA_CACHE_SIZE:
                _meta_cache.popitem(last=False)
        return meta


# ----------------------------------------------------------------- seleção ---

@dataclass
class Selection:
    indices: list[np.ndarray]  # índices escolhidos em cada dimensão (ordenados)

    @property
    def shape(self):
        return tuple(len(i) for i in self.indices)


def _range_idx(values: np.ndarray, lo: float | None, hi: float | None, name: str) -> np.ndarray:
    if lo is None and hi is None:
        return np.arange(len(values))
    lo = -np.inf if lo is None else lo
    hi = np.inf if hi is None else hi
    if lo > hi:
        raise SelectionError(f"{name}: mínimo maior que máximo")
    idx = np.nonzero((values >= lo) & (values <= hi))[0]
    if idx.size == 0:
        # área menor que a resolução: pega o ponto de grade mais próximo do centro
        center = (lo + hi) / 2 if np.isfinite(lo) and np.isfinite(hi) else (lo if np.isfinite(lo) else hi)
        if center < values.min() - 0.5 or center > values.max() + 0.5:
            raise SelectionError(
                f"{name} fora do domínio ({values.min():.2f} a {values.max():.2f})"
            )
        idx = np.array([int(np.abs(values - center).argmin())])
    return idx


def build_selection(
    meta: VarMeta,
    lat_min=None, lat_max=None, lon_min=None, lon_max=None,
    start: datetime | None = None, end: datetime | None = None,
    time_step: int = 1, levels: list[float] | None = None,
) -> Selection:
    def norm_lon(x):
        return None if x is None else (x - 360.0 if x > 180.0 else x)

    lon_min, lon_max = norm_lon(lon_min), norm_lon(lon_max)
    out = []
    for dim, n in zip(meta.dims, meta.shape):
        if dim == "lat":
            out.append(_range_idx(meta.coords["lat"], lat_min, lat_max, "latitude"))
        elif dim == "lon":
            out.append(_range_idx(meta.coords["lon"], lon_min, lon_max, "longitude"))
        elif dim == "time":
            t = meta.times
            mask = np.ones(n, bool)
            if start is not None:
                mask &= t >= pd.Timestamp(start).tz_localize(None)
            if end is not None:
                mask &= t <= pd.Timestamp(end).tz_localize(None)
            idx = np.nonzero(mask)[0][:: max(1, time_step)]
            if idx.size == 0:
                raise SelectionError(
                    f"nenhum tempo no intervalo; disponível {t[0]} a {t[-1]}"
                )
            out.append(idx)
        elif dim in ("lev", "plev", "level") and levels:
            vals = meta.coords[dim]
            idx = []
            for lv in levels:
                hit = np.nonzero(np.isclose(vals, lv))[0]
                if hit.size == 0:
                    raise SelectionError(
                        f"nível {lv} não existe; disponíveis: {', '.join(f'{v:g}' for v in vals)}"
                    )
                idx.append(hit[0])
            out.append(np.array(sorted(set(idx))))
        else:
            out.append(np.arange(n))
    return Selection(out)


def needed_chunks(meta: VarMeta, sel: Selection) -> list[tuple[int, ...]]:
    per_dim = []
    for idx, c in zip(sel.indices, meta.chunks):
        per_dim.append(sorted({int(i) // c * c for i in idx}))
    from itertools import product

    return [tuple(p) for p in product(*per_dim)]


def estimate_bytes(meta: VarMeta, chunks) -> int:
    return sum(meta.chunk_index[c][1] for c in chunks if c in meta.chunk_index)


# -------------------------------------------------------- decodificação ---

def _decode_chunk(raw: bytes, meta: VarMeta) -> np.ndarray:
    data = raw
    for name in reversed(meta.filters):  # desfaz na ordem inversa da escrita
        if name == "gzip":
            data = zlib.decompress(data)
        elif name == "fletcher32":
            data = data[:-4]
        elif name == "shuffle":
            ts = meta.dtype.itemsize
            arr = np.frombuffer(data, np.uint8)
            data = arr.reshape(ts, -1).T.tobytes()
    return np.frombuffer(data, dtype=meta.dtype).reshape(meta.chunks)


def _fill_value(meta: VarMeta):
    fv = meta.attrs.get("_FillValue")
    if fv is None:
        fv = meta.attrs.get("missing_value")
    return fv


# --------------------------------------------------------------- escrita ---

def write_subset(meta: VarMeta, sel: Selection, out_path: str, source_note: str) -> None:
    """Baixa os chunks necessários e grava o recorte em NetCDF4 (out_path)."""
    import netCDF4

    chunks = needed_chunks(meta, sel)
    fv = _fill_value(meta)

    with netCDF4.Dataset(out_path, "w", format="NETCDF4") as nc:
        g = dict(meta.global_attrs)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        g["history"] = (
            f"{stamp}: recorte gerado pela eta-subset-api a partir de {source_note}"
            + (f"\n{g['history']}" if "history" in g else "")
        )
        g["source_url"] = meta.url
        for k, v in g.items():
            nc.setncattr(k, v)

        for dim, idx in zip(meta.dims, sel.indices):
            nc.createDimension(dim, len(idx))
            if dim in meta.coords:
                cv = nc.createVariable(dim, meta.coord_dtypes[dim].newbyteorder("="), (dim,))
                for k, v in meta.coord_attrs[dim].items():
                    if k != "_FillValue":
                        cv.setncattr(k, v)
                cv[:] = meta.coords[dim][idx]

        out_chunks = tuple(
            1 if d in ("time", "lev", "plev", "level") else len(i)
            for d, i in zip(meta.dims, sel.indices)
        )
        var = nc.createVariable(
            meta.name, meta.dtype.newbyteorder("="), meta.dims,
            zlib=config.OUTPUT_COMPLEVEL > 0, complevel=max(1, config.OUTPUT_COMPLEVEL),
            chunksizes=out_chunks, fill_value=fv,
        )
        for k, v in meta.attrs.items():
            if k != "_FillValue":
                var.setncattr(k, v)

        if meta.fast_path:
            _copy_fast(meta, sel, chunks, var)
        else:
            _copy_h5py(meta, sel, var)


def _placement(meta: VarMeta, sel: Selection, coff: tuple[int, ...]):
    """Índices dentro do chunk e posições correspondentes na saída."""
    inner, outer = [], []
    for idx, o, c in zip(sel.indices, coff, meta.chunks):
        m = (idx >= o) & (idx < o + c)
        outer.append(np.nonzero(m)[0])
        inner.append(idx[m] - o)
    return inner, outer


def _assign(var, outer, block):
    # posições de saída: contíguas na maior parte dos casos -> fatias
    key = []
    for pos in outer:
        if pos.size and pos[-1] - pos[0] + 1 == pos.size:
            key.append(slice(int(pos[0]), int(pos[-1]) + 1))
        else:
            key.append(pos)
    var[tuple(key)] = block


def _copy_fast(meta: VarMeta, sel: Selection, chunks, var) -> None:
    fs = filesystem()
    url = meta.url
    present = [c for c in chunks if c in meta.chunk_index]
    for b in range(0, len(present), config.BATCH_CHUNKS):
        batch = present[b : b + config.BATCH_CHUNKS]
        starts = [meta.chunk_index[c][0] for c in batch]
        ends = [s + meta.chunk_index[c][1] for s, c in zip(starts, batch)]
        raws = fs.cat_ranges([url] * len(batch), starts, ends, batch_size=config.CONCURRENCY)
        for coff, raw in zip(batch, raws):
            if isinstance(raw, Exception):
                raise raw
            arr = _decode_chunk(raw, meta)
            inner, outer = _placement(meta, sel, coff)
            _assign(var, outer, arr[np.ix_(*inner)])
    # chunks nunca gravados no HDF5 ficam com _FillValue (o netCDF4 já preenche)


def _copy_h5py(meta: VarMeta, sel: Selection, var) -> None:
    """Caminho genérico (filtros não suportados): lê pelo h5py, passo a passo."""
    with _open_remote(meta.url) as f, h5py.File(f, "r") as h:
        d = h[meta.name]
        first, rest = sel.indices[0], sel.indices[1:]
        slices = tuple(slice(int(i.min()), int(i.max()) + 1) for i in rest)
        for k, i in enumerate(first):
            block = d[(int(i),) + slices]
            block = block[np.ix_(*[ix - ix.min() for ix in rest])] if rest else block
            var[(k,) + (slice(None),) * len(rest)] = block


def describe(meta: VarMeta) -> dict:
    info = {
        "variable": meta.name,
        "long_name": meta.attrs.get("long_name"),
        "units": meta.attrs.get("units"),
        "dims": list(meta.dims),
        "shape": list(meta.shape),
        "chunks": list(meta.chunks),
        "remote_bytes_per_chunk": int(
            np.mean([s for _, s, _ in meta.chunk_index.values()])
        ) if meta.chunk_index else 0,
        "lat": [float(meta.coords["lat"].min()), float(meta.coords["lat"].max())]
        if "lat" in meta.coords else None,
        "lon": [float(meta.coords["lon"].min()), float(meta.coords["lon"].max())]
        if "lon" in meta.coords else None,
        "fast_path": meta.fast_path,
    }
    if meta.times is not None:
        t = meta.times
        info["time"] = {
            "start": t[0].isoformat(),
            "end": t[-1].isoformat(),
            "count": len(t),
            "step_hours": float((t[1] - t[0]).total_seconds() / 3600) if len(t) > 1 else None,
        }
    for lv in ("lev", "plev", "level"):
        if lv in meta.coords:
            info["levels"] = [float(v) for v in meta.coords[lv]]
            info["level_units"] = meta.coord_attrs[lv].get("units")
    return info

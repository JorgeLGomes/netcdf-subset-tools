"""API para baixar recortes por área (e tempo/nível) das previsões do Eta (SisMOM/CPTEC)."""
from __future__ import annotations

import math
import os
import tempfile
from datetime import datetime
from typing import Optional

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from . import catalog, config, reader

app = FastAPI(
    title="Eta NetCDF subset API",
    version="1.0.0",
    description=(
        "Recorta por área, período e nível os NetCDF das previsões do modelo Eta "
        "(SisMOM) publicados em ftp.cptec.inpe.br, lendo só os blocos necessários "
        "via HTTP Range, sem baixar o arquivo inteiro."
    ),
)


def _resolve_run(run: str) -> str:
    try:
        return catalog.latest_run() if run == "latest" else catalog.validate_run(run)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except catalog.NotFound as e:
        raise HTTPException(404, str(e))


def _file(run: str, variable: str) -> catalog.FileEntry:
    try:
        return catalog.get_file(run, variable)
    except catalog.NotFound as e:
        raise HTTPException(404, str(e))


@app.get("/")
def root():
    return {
        "service": "eta-subset-api",
        "docs": "/docs",
        "source": config.BASE_URL,
        "examples": [
            "/runs",
            "/runs/latest/variables",
            "/runs/2026121500/variables/tas",
            "/subset/2026121500/tas?lat_min=-24&lat_max=-22&lon_min=-47&lon_max=-45"
            "&start=2026-12-15T00:00&end=2026-12-16T00:00",
        ],
    }


@app.get("/runs")
def runs():
    try:
        rs = catalog.list_runs()
    except catalog.NotFound as e:
        raise HTTPException(502, f"não foi possível ler {e}")
    return {"latest": rs[-1] if rs else None, "count": len(rs), "runs": rs}


@app.get("/runs/{run}/variables")
def variables(run: str):
    run = _resolve_run(run)
    try:
        files = catalog.list_files(run)
    except catalog.NotFound as e:
        raise HTTPException(404, str(e))
    return {
        "run": run,
        "variables": [
            {
                "variable": f.variable,
                "table": f.table,
                "frequency": f.frequency,
                "size": f.size,
                "filename": f.filename,
            }
            for f in sorted(files.values(), key=lambda f: f.variable)
        ],
    }


@app.get("/runs/{run}/variables/{variable}")
def variable_info(run: str, variable: str):
    run = _resolve_run(run)
    entry = _file(run, variable)
    meta = reader.load_meta(entry.url, variable)
    return {"run": run, "url": entry.url, **reader.describe(meta)}


def _parse_levels(levels: Optional[str]):
    if not levels:
        return None
    try:
        return [float(x) for x in levels.replace(";", ",").split(",") if x.strip()]
    except ValueError:
        raise HTTPException(400, "levels deve ser uma lista de números, ex.: 850,500")


def _parse_time(value: Optional[str], name: str):
    if not value:
        return None
    v = value.strip()
    try:
        if v.isdigit() and len(v) in (8, 10):
            return datetime.strptime(v, "%Y%m%d%H" if len(v) == 10 else "%Y%m%d")
        ts = pd.Timestamp(v)
        return (ts.tz_convert("UTC").tz_localize(None) if ts.tzinfo else ts).to_pydatetime()
    except ValueError:
        raise HTTPException(400, f"{name} inválido: {value!r}")


@app.get(
    "/subset/{run}/{variable}",
    responses={200: {"content": {"application/x-netcdf": {}}}},
)
def subset(
    run: str,
    variable: str,
    lat_min: Optional[float] = Query(None, ge=-90, le=90, description="Latitude sul (graus)"),
    lat_max: Optional[float] = Query(None, ge=-90, le=90, description="Latitude norte (graus)"),
    lon_min: Optional[float] = Query(None, ge=-180, le=360, description="Longitude oeste (-180..180 ou 0..360)"),
    lon_max: Optional[float] = Query(None, ge=-180, le=360, description="Longitude leste (-180..180 ou 0..360)"),
    bbox: Optional[str] = Query(None, description="Alternativa: lon_min,lat_min,lon_max,lat_max"),
    start: Optional[str] = Query(None, description="Início (UTC): 2026-12-15T06, 2026-12-15 ou 2026121506"),
    end: Optional[str] = Query(None, description="Fim (UTC, inclusivo), mesmos formatos"),
    step: int = Query(1, ge=1, description="Pega 1 a cada N passos de tempo"),
    levels: Optional[str] = Query(None, description="Níveis de pressão (hPa), ex.: 850,500"),
    dry_run: bool = Query(False, description="Só estima o tamanho, sem baixar"),
):
    """Devolve um NetCDF4 com o recorte pedido.

    Os arquivos remotos guardam cada passo de tempo/nível do domínio inteiro num
    bloco comprimido de ~4 MB. Por isso o custo depende do número de tempos e
    níveis, não do tamanho da área: limite o período com start/end/step.
    """
    if bbox:
        try:
            lon_min, lat_min, lon_max, lat_max = [float(x) for x in bbox.split(",")]
        except ValueError:
            raise HTTPException(400, "bbox deve ser lon_min,lat_min,lon_max,lat_max")

    start_t, end_t = _parse_time(start, "start"), _parse_time(end, "end")
    run = _resolve_run(run)
    entry = _file(run, variable)
    meta = reader.load_meta(entry.url, variable)
    try:
        sel = reader.build_selection(
            meta, lat_min, lat_max, lon_min, lon_max, start_t, end_t, step, _parse_levels(levels)
        )
    except reader.SelectionError as e:
        raise HTTPException(400, str(e))

    chunks = reader.needed_chunks(meta, sel)
    remote = reader.estimate_bytes(meta, chunks)
    est = {
        "run": run,
        "variable": variable,
        "dims": dict(zip(meta.dims, sel.shape)),
        "remote_chunks": len(chunks),
        "remote_bytes": remote,
        "output_values": int(math.prod(sel.shape)),
        "max_remote_bytes": config.MAX_REMOTE_BYTES,
    }
    if dry_run:
        return est
    if remote > config.MAX_REMOTE_BYTES:
        raise HTTPException(
            413,
            f"o recorte exige ler {remote/1e9:.1f} GB do FTP (limite "
            f"{config.MAX_REMOTE_BYTES/1e9:.1f} GB). Reduza o período (start/end), "
            "use step ou escolha menos níveis.",
        )

    fd, path = tempfile.mkstemp(suffix=".nc", prefix="eta_subset_")
    os.close(fd)
    try:
        reader.write_subset(meta, sel, path, entry.url)
    except Exception:
        os.unlink(path)
        raise

    def part(v):
        return "" if v is None else f"{v:g}"

    name = f"{variable}_{run}"
    if any(v is not None for v in (lat_min, lat_max, lon_min, lon_max)):
        name += f"_lat{part(lat_min)}_{part(lat_max)}_lon{part(lon_min)}_{part(lon_max)}"
    if meta.times is not None:
        t = meta.times[sel.indices[meta.dims.index("time")]]
        name += f"_{t[0]:%Y%m%d%H}-{t[-1]:%Y%m%d%H}"
    return FileResponse(
        path,
        media_type="application/x-netcdf",
        filename=name + ".nc",
        background=BackgroundTask(os.unlink, path),
        headers={"X-Remote-Bytes": str(remote)},
    )

"""Descoberta de rodadas e variáveis a partir da listagem HTTP do FTP do CPTEC."""
from __future__ import annotations

import html
import re
import threading
import time
from dataclasses import dataclass

import fsspec

from . import config

RUN_RE = re.compile(r'href="(\d{10})/"')
ROW_RE = re.compile(
    r'href="(?P<name>[^"/]+\.nc)".*?indexcollastmod">\s*(?P<mod>[^<]*?)\s*<.*?'
    r'indexcolsize">\s*(?P<size>[^<]*?)\s*<',
    re.S,
)
NAME_RE = re.compile(r"^(?P<var>[A-Za-z0-9]+)_(?P<table>[A-Za-z0-9]+)_(?P<rest>.+)\.nc$")


class NotFound(Exception):
    pass


@dataclass
class FileEntry:
    variable: str
    table: str
    filename: str
    url: str
    size: str
    last_modified: str

    @property
    def frequency(self) -> str:
        t = self.table
        if t == "fx":
            return "fixed"
        m = re.match(r"(\d+hr|day|mon)", t)
        return m.group(1) if m else t


_fs = None
_fs_lock = threading.Lock()


def filesystem():
    """HTTPFileSystem compartilhado; trust_env=True respeita HTTP(S)_PROXY."""
    global _fs
    with _fs_lock:
        if _fs is None:
            import aiohttp

            _fs = fsspec.filesystem(
                "https",
                client_kwargs={
                    "trust_env": True,
                    "timeout": aiohttp.ClientTimeout(total=config.HTTP_TIMEOUT),
                },
                skip_instance_cache=True,
            )
        return _fs


_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()


def _cached(key, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < config.LISTING_TTL:
            return hit[1]
    value = fn()
    with _cache_lock:
        _cache[key] = (now, value)
    return value


def _get_text(url: str) -> str:
    try:
        return filesystem().cat_file(url).decode("utf-8", errors="replace")
    except FileNotFoundError as e:
        raise NotFound(url) from e


def list_runs() -> list[str]:
    def load():
        return sorted(set(RUN_RE.findall(_get_text(config.BASE_URL))))

    return _cached("runs", load)


def validate_run(run: str) -> str:
    if not re.fullmatch(r"\d{10}", run or ""):
        raise ValueError("run deve ter o formato AAAAMMDDHH, ex.: 2026121500")
    return run


def latest_run() -> str:
    """Rodada mais recente que já tem arquivos do modelo publicados."""
    for run in reversed(list_runs()):
        try:
            if list_files(run):
                return run
        except NotFound:
            continue
    raise NotFound("nenhuma rodada com arquivos do modelo encontrada")


def run_url(run: str) -> str:
    return f"{config.BASE_URL}{validate_run(run)}/{config.MODEL_PATH}"


def list_files(run: str) -> dict[str, FileEntry]:
    url = run_url(run)

    def load():
        text = _get_text(url)
        out: dict[str, FileEntry] = {}
        for m in ROW_RE.finditer(text):
            name = html.unescape(m.group("name"))
            nm = NAME_RE.match(name)
            if not nm:
                continue
            out[nm.group("var")] = FileEntry(
                variable=nm.group("var"),
                table=nm.group("table"),
                filename=name,
                url=url + name,
                size=m.group("size").strip(),
                last_modified=m.group("mod").strip(),
            )
        return out

    files = _cached(f"files:{run}", load)
    if not files:
        raise NotFound(f"nenhum arquivo NetCDF em {url}")
    return files


def get_file(run: str, variable: str) -> FileEntry:
    files = list_files(run)
    if variable not in files:
        raise NotFound(
            f"variável '{variable}' não existe na rodada {run}. "
            f"Disponíveis: {', '.join(sorted(files))}"
        )
    return files[variable]

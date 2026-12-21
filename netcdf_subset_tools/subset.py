#!/usr/bin/env python3
"""Recorta por área, período e nível os NetCDF do SisMOM (CPTEC/INPE) direto do servidor.

As fontes (modelos) ficam cadastradas em sources.yaml (ou no YAML indicado por --sources
ou pela variável $SISMOM_SOURCES). O script lê só os blocos
necessários de cada arquivo via HTTP Range, sem baixar o arquivo inteiro, e grava
um NetCDF4 com o recorte.

Nas máquinas do INPE os mesmos arquivos estão num disco compartilhado
(/pesq/dados/sismom/SisMOM/sismom_forecast no cluster e /dados/sismom/SisMOM/sismom_forecast
nas outras servidoras). Quando a pasta existe, os arquivos são lidos direto dali, sem
passar pelo servidor; --disco DIR (ou $SISMOM_DISCO) indica outra pasta e --disco nenhum
volta ao servidor.

Exemplos:
    sismom-subset                       # modo interativo (menus)
    sismom-subset --list-sources
    sismom-subset --source eta --list-runs
    sismom-subset --source besm-atmos --run 2026121500 --list-vars
    sismom-subset --source eta --var ta --info

    # Eta: temperatura a 2 m sobre SP nas primeiras 24 h
    sismom-subset --source eta --run 2026121500 --var tas \\
        --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-16T00

    # BESM atmosfera: vento em 850/200 hPa, saída diária (tabela "day")
    sismom-subset --source besm-atmos --var ua:day va:day \\
        --levels 850 200 --bbox -80 -40 -30 10 -o saida/

    # MOM regional: temperatura do mar até 100 m, ponto mais próximo
    sismom-subset --source mom-regional --var thetao \\
        --point -38.4 -13.1 --level-range 0 100 --start 2026-12-15 --end 2026-12-20

    # Eta: chuva acumulada em 24 h, janelas a cada 6 h, a partir de 15/12 12Z, em mm
    sismom-subset --source eta --run 2026121500 --var pr --bbox -50 -25 -40 -15 \\
        --acumular 24h --acum-inicio 2026-12-15T12 --acum-passo 6h --end 2026-12-18 -f nc png

Listagens, metadados e o índice de blocos de cada arquivo ficam em cache em
~/.cache/sismom_subset (ou $SISMOM_CACHE); veja --no-cache, --refresh-cache e --clear-cache.
Várias variáveis são processadas em paralelo (-j, padrão 4).

Instalação: pip install "netcdf-subset-tools[all] @ git+https://github.com/JorgeLGomes/netcdf-subset-tools"
  cria os comandos sismom-subset e sismom-convert. O extra [gis] traz o rasterio (tif, cog,
  xml e wms) e o [mapas], o matplotlib (png e pnggeo). Sem instalar, na pasta do repositório,
  rode python sismom_subset.py com as mesmas opções.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import pickle
import sys
import threading
import time
import warnings
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import product

import fsspec

from . import paletas
import h5py
import numpy as np
import pandas as pd
import xarray as xr
import yaml

PACKAGE_SOURCES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sources.yaml")
DEFAULT_SOURCES = os.environ.get("SISMOM_SOURCES") or PACKAGE_SOURCES
LEVEL_NAMES = {"lev", "plev", "level", "levels", "z_l", "z_i", "depth", "height", "zlev", "ct"}
LON_UNITS = {"degrees_east", "degree_east", "degrees_e", "degree_e", "degreese"}
LAT_UNITS = {"degrees_north", "degree_north", "degrees_n", "degree_n", "degreesn"}


class SubsetError(Exception):
    pass


# ------------------------------------------------------- cache local ---
# Listagens, metadados (coordenadas, atributos, tempos) e o índice de blocos de cada
# arquivo ficam guardados em disco. Os metadados são revalidados pelo ETag do
# servidor (uma requisição HEAD), então um arquivo regravado é relido.

CACHE_DIR = os.environ.get("SISMOM_CACHE") or os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"), "sismom_subset")
CACHE = {"on": True, "refresh": False}
TTL_RUNS = 600        # s: lista de rodadas
TTL_LISTING = 3600    # s: arquivos de uma rodada


def _cache_file(kind: str, key: str) -> str:
    h = hashlib.sha1(key.encode()).hexdigest()
    return os.path.join(CACHE_DIR, kind, h[:2], h + ".pkl")


def cache_get(kind: str, key: str, max_age: float | None = None):
    if not CACHE["on"] or CACHE["refresh"]:
        return None
    path = _cache_file(kind, key)
    try:
        if max_age is not None and time.time() - os.path.getmtime(path) > max_age:
            return None
        with open(path, "rb") as fh:
            obj = pickle.load(fh)
        return obj if obj.get("key") == key else None
    except Exception:  # noqa: BLE001  (ausente, corrompido ou de outra versão)
        return None


def cache_put(kind: str, key: str, obj: dict):
    if not CACHE["on"]:
        return
    path = _cache_file(kind, key)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "wb") as fh:
            pickle.dump({**obj, "key": key}, fh, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, path)
    except OSError:
        pass


def clear_cache() -> int:
    import shutil
    n = sum(len(fs) for _, _, fs in os.walk(CACHE_DIR)) if os.path.isdir(CACHE_DIR) else 0
    shutil.rmtree(CACHE_DIR, ignore_errors=True)
    return n


# O servidor às vezes derruba conexões (ServerDisconnected, reset); repetimos com espera.
RETRIES = 4


def _transient(e: BaseException) -> bool:
    import asyncio
    try:
        import aiohttp
        net = (aiohttp.ClientError, asyncio.TimeoutError, ConnectionError, OSError)
    except ImportError:
        net = (asyncio.TimeoutError, ConnectionError, OSError)
    return isinstance(e, net) and not isinstance(e, FileNotFoundError)


def retry(fn, *args, what="leitura", **kw):
    for k in range(RETRIES):
        try:
            return fn(*args, **kw)
        except Exception as e:  # noqa: BLE001
            # h5py embrulha erros de leitura do arquivo remoto em OSError/RuntimeError
            if k == RETRIES - 1 or not (_transient(e) or "disconnect" in str(e).lower()
                                        or "reset" in str(e).lower()):
                raise
            time.sleep(1.5 * 2 ** k)


# Trava única para h5py, netCDF4 e xarray (as bibliotecas HDF5/netCDF-C não são
# seguras entre threads). É a mesma trava que o xarray usa ao ler NetCDF4.
try:
    from xarray.backends.netCDF4_ import NETCDF4_PYTHON_LOCK as HDF_LOCK
except Exception:  # noqa: BLE001
    HDF_LOCK = threading.Lock()
# O h5py tem trava própria. Só quando várias variáveis rodam em paralelo (netCDF4
# gravando numa thread e h5py lendo noutra) as leituras do h5py também usam HDF_LOCK,
# para o caso de as duas bibliotecas dividirem a mesma libhdf5 (ex.: conda).
_H5 = {"lock": False}


def h5_lock():
    import contextlib
    return HDF_LOCK if _H5["lock"] else contextlib.nullcontext()


# ------------------------------------------------------------------ rede ---

_FS = None


# ---------------------------------------------------------------- ajuste ao hardware
# O paralelismo padrão é calculado pela máquina (núcleos de CPU e memória livre) e sempre
# respeita um teto de conexões simultâneas ao servidor do CPTEC, para não sobrecarregá-lo.
# Tudo pode ser fixado pela linha de comando (-j, --concurrency, --mem-gb) ou por variáveis
# de ambiente (SISMOM_JOBS, SISMOM_CONCURRENCY, SISMOM_MEM_GB, SISMOM_MAX_CONNECTIONS).

MAX_CONNECTIONS_DEFAULT = 32   # teto de conexões simultâneas ao servidor, somando todas as variáveis
MAX_JOBS = 8                   # variáveis em paralelo, no máximo
MEM_FRACTION = 0.4             # fração da memória livre usada pelos lotes de blocos


def _env_num(name: str, kind=int):
    v = os.environ.get(name, "").strip()
    if not v:
        return None
    try:
        x = kind(v)
    except ValueError:
        warnings.warn(f"{name}={v!r} ignorado (não é um número)")
        return None
    return x if x > 0 else None


def max_connections() -> int:
    return _env_num("SISMOM_MAX_CONNECTIONS") or MAX_CONNECTIONS_DEFAULT


def cpu_count() -> int:
    """Núcleos que este processo pode usar (afinidade e limite de contêiner incluídos)."""
    if hasattr(os, "process_cpu_count"):          # Python 3.13+
        n = os.process_cpu_count()
    elif hasattr(os, "sched_getaffinity"):
        n = len(os.sched_getaffinity(0))
    else:
        n = os.cpu_count()
    n = n or 1
    try:  # cgroup v2 (Docker, Kubernetes): "cota período" ou "max período"
        with open("/sys/fs/cgroup/cpu.max") as fh:
            quota, period = fh.read().split()[:2]
        if quota != "max":
            n = min(n, max(1, -(-int(quota) // int(period))))
    except (OSError, ValueError):
        pass
    return n


def available_memory() -> int | None:
    """Memória livre em bytes (considera o limite do contêiner), ou None se não souber."""
    mem = None
    if sys.platform == "win32":
        try:
            import ctypes

            class MEMSTAT(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMSTAT()
            st.dwLength = ctypes.sizeof(MEMSTAT)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                mem = int(st.ullAvailPhys)
        except Exception:  # noqa: BLE001
            mem = None
    else:
        try:
            with open("/proc/meminfo") as fh:
                for line in fh:
                    if line.startswith("MemAvailable:"):
                        mem = int(line.split()[1]) * 1024
                        break
        except OSError:
            pass
        if mem is None:
            try:
                mem = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_AVPHYS_PAGES")
            except (ValueError, OSError, AttributeError):
                mem = None
        try:  # limite do contêiner (cgroup v2)
            with open("/sys/fs/cgroup/memory.max") as fh:
                lim = fh.read().strip()
            if lim != "max":
                with open("/sys/fs/cgroup/memory.current") as fh:
                    free = int(lim) - int(fh.read().strip())
                mem = free if mem is None else min(mem, free)
        except (OSError, ValueError):
            pass
    return mem if mem and mem > 0 else None


@dataclass
class Tuning:
    cpus: int
    mem_free: int | None      # bytes livres detectados
    jobs: int                 # variáveis em paralelo
    concurrency: int          # requisições simultâneas ao servidor, somando todas as variáveis
    decoders: int             # threads de descompressão
    mem_budget: int           # bytes para os lotes de blocos (todas as variáveis)
    max_conn: int             # teto de conexões ao servidor
    origin: dict = field(default_factory=dict)  # "auto" ou de onde veio cada valor

    def per_job_concurrency(self) -> int:
        return max(2, self.concurrency // max(1, self.jobs))

    def per_job_budget(self) -> int:
        return max(64 * 2**20, self.mem_budget // max(1, self.jobs))

    def describe(self) -> str:
        mem = f"{self.mem_free / 2**30:.1f} GB livres" if self.mem_free else "memória livre desconhecida"
        o = lambda k: "" if self.origin.get(k, "auto") == "auto" else f" ({self.origin[k]})"
        return (f"hardware: {self.cpus} núcleos, {mem} -> {self.jobs} variável(is) em paralelo{o('jobs')}, "
                f"{self.concurrency} conexões{o('concurrency')} (teto {self.max_conn}), "
                f"{self.decoders} threads de descompressão, "
                f"{self.mem_budget / 2**30:.1f} GB para os lotes{o('mem')}")


def auto_tuning(n_vars: int = 1, jobs: int | None = None, concurrency: int | None = None,
                mem_gb: float | None = None) -> Tuning:
    """Paralelismo adequado à máquina. Valores dados (argumentos ou variáveis de ambiente)
    têm prioridade sobre os calculados; o teto de conexões vale sempre."""
    cpus = cpu_count()
    free = available_memory()
    origin = {}
    cap = max_connections()

    if mem_gb is None and _env_num("SISMOM_MEM_GB", float):
        mem_gb, origin["mem"] = _env_num("SISMOM_MEM_GB", float), "SISMOM_MEM_GB"
    elif mem_gb is not None:
        origin["mem"] = "--mem-gb"
    if mem_gb:
        budget = int(mem_gb * 2**30)
    elif free:
        budget = int(min(max(free * MEM_FRACTION, 256 * 2**20), 16 * 2**30))
    else:
        budget = 1 * 2**30

    # variáveis em paralelo: metade dos núcleos (cada uma usa rede, descompressão e disco),
    # no máximo MAX_JOBS, e pelo menos 256 MB de lote para cada uma
    auto_jobs = max(1, min(MAX_JOBS, cpus // 2, budget // (256 * 2**20)))
    if jobs is None and _env_num("SISMOM_JOBS"):
        jobs, origin["jobs"] = _env_num("SISMOM_JOBS"), "SISMOM_JOBS"
    elif jobs is not None:
        origin["jobs"] = "-j"
    jobs = max(1, min(jobs or auto_jobs, max(1, n_vars)))

    # requisições: a rede espera mais do que processa, então 4 por núcleo, de 8 até o teto
    auto_conc = max(8, 4 * cpus)
    if concurrency is None and _env_num("SISMOM_CONCURRENCY"):
        concurrency, origin["concurrency"] = _env_num("SISMOM_CONCURRENCY"), "SISMOM_CONCURRENCY"
    elif concurrency is not None:
        origin["concurrency"] = "--concurrency"
    concurrency = max(1, min(concurrency or auto_conc, cap))

    decoders = max(2, min(cpus, 16))
    return Tuning(cpus, free, jobs, concurrency, decoders, budget, cap, origin)


TUNING: Tuning | None = None   # definido em main(); bibliotecas usam auto_tuning() sob demanda


def tuning() -> Tuning:
    global TUNING
    if TUNING is None:
        TUNING = auto_tuning()
    return TUNING


def batch_for(meta, concurrency: int, budget: int) -> int:
    """Blocos por lote: o que cabe no orçamento de memória (o lote descomprimido mais o
    seguinte, que já está sendo baixado), entre 2 e 64. concurrency fica na assinatura para
    ajustes futuros; com o teto de 32 conexões, 64 blocos já mantêm a rede ocupada."""
    chunk = int(np.prod(meta.chunks)) * meta.dtype.itemsize
    return max(2, min(64, int(budget // (2 * max(chunk, 1)))))


def filesystem(timeout: int = 300):
    """HTTPFileSystem; trust_env=True respeita HTTP(S)_PROXY do ambiente. O conector limita
    as conexões simultâneas ao servidor (teto SISMOM_MAX_CONNECTIONS, padrão 32)."""
    global _FS
    if _FS is None:
        import aiohttp

        limit = max_connections()

        async def get_client(**kw):
            return aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=limit), **kw)

        _FS = fsspec.filesystem(
            "https", get_client=get_client,
            client_kwargs={"trust_env": True, "timeout": aiohttp.ClientTimeout(total=timeout)},
        )
    return _FS


def _get_text(url: str) -> str:
    try:
        return retry(filesystem().cat_file, url).decode("utf-8", errors="replace")
    except FileNotFoundError:
        raise SubsetError(f"não encontrado: {url}")


def _listing(url: str, ttl: float = TTL_LISTING) -> list[tuple[str, str]]:
    """(nome, tamanho) dos links de uma listagem de diretório do Apache (com cache),
    ou das entradas de uma pasta do disco (sem cache: o disco responde na hora)."""
    if em_disco(url):
        return _listing_local(url)
    hit = cache_get("listagem", url, ttl)
    if hit is not None:
        return hit["items"]
    out = _parse_listing(_get_text(url))
    cache_put("listagem", url, {"items": out})
    return out


def _parse_listing(text: str) -> list[tuple[str, str]]:
    out = []
    for m in re.finditer(r'<a href="([^"?/][^"]*)"', text):
        name = html.unescape(m.group(1))
        if name.startswith(("http:", "https:", "/")):
            continue
        tail = text[m.end(): m.end() + 400]
        sm = re.search(r'indexcolsize">\s*([^<]*?)\s*<', tail) or re.search(
            r"\s(\d+(?:\.\d+)?[KMGT]?)\s*$", re.sub(r"<[^>]+>", " ", tail.split("\n")[0]))
        out.append((name, sm.group(1).strip() if sm else ""))
    return out


# --------------------------------------------------------- disco local ---
# Nas máquinas do INPE os arquivos do servidor estão num disco compartilhado, com a mesma
# árvore de pastas (o "disco" de cada fonte no sources.yaml). Quando a pasta existe, as
# listagens e as leituras vão direto ao disco: nada passa pela rede. Um endereço sem
# http(s):// é um caminho local, e as funções de leitura abaixo tratam os dois casos.

DISCO_DESLIGADO = ("", "0", "nao", "não", "nenhum", "off", "none", "no")
# segundos à espera dos primeiros bytes de um arquivo do disco antes de ler do servidor
# (0 = espera o que for preciso). Num NFS com arquivos em camada lenta, a leitura pode
# ficar parada por minutos, sem atender nem ao Ctrl+C.
DISCO_ESPERA = float(os.environ.get("SISMOM_DISCO_ESPERA", "20"))
_DISCO_ESCOLHIDO: str | None = None   # --disco; None = $SISMOM_DISCO ou as pastas da fonte
_LENTOS: set[str] = set()             # arquivos do disco que não responderam nesta execução


def usar_disco(caminho: str | None):
    """Escolhe a pasta local que espelha o servidor ('nenhum' desliga; None volta ao padrão)."""
    global _DISCO_ESCOLHIDO
    _DISCO_ESCOLHIDO = caminho


def em_disco(url: str) -> bool:
    return not url.startswith(("http://", "https://"))


def _disco_escolhido() -> str | None:
    return _DISCO_ESCOLHIDO if _DISCO_ESCOLHIDO is not None else os.environ.get("SISMOM_DISCO")


def disco_raiz(candidatas) -> str | None:
    """Pasta local em uso para uma fonte: a de --disco/$SISMOM_DISCO, senão a primeira das
    `candidatas` (campo disco da fonte) que existe; None = lê do servidor."""
    escolha = _disco_escolhido()
    if escolha is not None:
        if escolha.strip().lower() in DISCO_DESLIGADO:
            return None
        if not candidatas:  # fonte de outro servidor: o disco do SisMOM não vale para ela
            return None
        caminho = os.path.abspath(os.path.expanduser(escolha))
        if not os.path.isdir(caminho):
            raise SubsetError(f"a pasta do disco não existe: {caminho} "
                              f"(use --disco nenhum para ler do servidor)")
        return caminho
    return next((os.path.abspath(c) for c in candidatas or () if os.path.isdir(c)), None)


def _sem_trava_hdf5():
    """Desliga a trava de arquivo do HDF5 (só leitura): em discos NFS a trava (flock) pode
    ficar parada ao abrir o arquivo. Quem já definiu HDF5_USE_FILE_LOCKING mantém o valor."""
    os.environ.setdefault("HDF5_USE_FILE_LOCKING", "FALSE")


def responde(caminho: str, espera: float | None = None) -> bool:
    """Se o disco entrega os primeiros bytes do arquivo em até `espera` segundos. A leitura
    fica numa thread à parte (uma leitura NFS parada não volta nem com Ctrl+C); se o tempo
    acabar, o arquivo fica marcado como lento até o fim da execução."""
    espera = DISCO_ESPERA if espera is None else espera
    if espera <= 0:
        return True
    if caminho in _LENTOS:
        return False
    feito = threading.Event()

    def ler():
        try:
            with open(caminho, "rb") as fh:
                fh.read(4096)
        except OSError:
            pass  # o erro aparece de novo, com a mensagem certa, na leitura de verdade
        feito.set()

    threading.Thread(target=ler, daemon=True, name="disco-responde").start()
    if feito.wait(espera):
        return True
    _LENTOS.add(caminho)
    return False


def _tamanho(n: int) -> str:
    """Tamanho no estilo da listagem do Apache (1.2G, 830M, 4.0K)."""
    for u in ("", "K", "M", "G", "T"):
        if n < 1024 or u == "T":
            return f"{n}" if not u else (f"{n:.1f}{u}" if n < 10 else f"{n:.0f}{u}")
        n /= 1024


def _listing_local(pasta: str) -> list[tuple[str, str]]:
    """(nome, tamanho) de uma pasta do disco, no formato de _parse_listing (pastas com /)."""
    try:
        nomes = sorted(os.listdir(pasta))
    except FileNotFoundError:
        raise SubsetError(f"não encontrado: {pasta}")
    out = []
    for n in nomes:
        p = os.path.join(pasta, n)
        try:
            if os.path.isdir(p):
                out.append((n + "/", ""))
            else:
                out.append((n, _tamanho(os.path.getsize(p))))
        except OSError:
            continue
    return out


def usable_url(fe, log=None) -> str:
    """Endereço para ler o arquivo: o do disco, ou o do servidor se o disco não responde."""
    if not em_disco(fe.url) or not fe.remote or responde(fe.url):
        return fe.url
    if log:
        log(f"{fe.filename}: o disco não respondeu em {DISCO_ESPERA:g} s; lendo do servidor "
            f"(SISMOM_DISCO_ESPERA=0 espera o disco)")
    return fe.remote


# --------------------------------------------------------------- fontes ---

@dataclass
class FileEntry:
    variable: str
    table: str
    period: str | None
    filename: str
    url: str
    size: str
    remote: str = ""   # o mesmo arquivo no servidor, quando url é o caminho no disco

    def period_range(self):
        if not self.period:
            return None
        a, b = self.period.split("-")
        fmt = lambda s: pd.Timestamp(datetime.strptime(s[:10], "%Y%m%d%H" if len(s) >= 10 else "%Y%m%d"))
        end = fmt(b)
        if len(b) == 8:
            end += pd.Timedelta(days=1)  # período diário cobre o dia todo
        return fmt(a), end


@dataclass
class Source:
    name: str
    path: str
    base_url: str
    runs_url: str
    run_regex: str
    filename_regex: str
    description: str = ""
    acumulacao: dict = field(default_factory=dict)  # var -> {unidade, tipo, zera} (campos acumulados)
    disco: list = field(default_factory=list)  # pastas locais que espelham base_url (a 1ª que existir)
    _files: dict = field(default_factory=dict, repr=False)

    def disk_root(self) -> str | None:
        """Pasta do disco em uso (com / no fim), ou None: lê do servidor."""
        raiz = disco_raiz(self.disco)
        if raiz is None:
            return None
        _sem_trava_hdf5()
        return raiz.rstrip("/") + "/"

    def _local(self, url: str) -> str | None:
        """O endereço do servidor traduzido para o disco (None se não está sob base_url)."""
        raiz = self.disk_root()
        if raiz is None or not url.startswith(self.base_url):
            return None
        return raiz + url[len(self.base_url):]

    def where(self) -> str:
        """De onde a fonte é lida, para as mensagens."""
        raiz = self.disk_root()
        return f"disco {raiz}" if raiz else f"servidor {self.base_url}"

    def runs(self) -> list[str]:
        rx = re.compile(rf"^({self.run_regex})/?$")
        local = self._local(self.runs_url)
        nomes = None
        if local is not None:
            try:
                nomes = _listing_local(local)
            except SubsetError:
                nomes = None  # a pasta das rodadas não está no disco: pergunta ao servidor
        if nomes is None:
            nomes = _listing(self.runs_url, TTL_RUNS)
        return sorted({m.group(1) for n, _ in nomes if (m := rx.match(n))})

    def run_url(self, run: str) -> str:
        parts = {"run": run, "yyyy": run[:4], "mm": run[4:6], "dd": run[6:8], "hh": run[8:10]}
        return self.base_url + self.path.format(**parts).lstrip("/")

    def run_path(self, run: str) -> str:
        """Pasta da rodada: no disco, se ela está lá; senão, o endereço no servidor."""
        url = self.run_url(run)
        local = self._local(url)
        return local if local is not None and os.path.isdir(local) else url

    def files(self, run: str) -> list[FileEntry]:
        if run not in self._files:
            url = self.run_url(run)
            where = self.run_path(run)
            rx = re.compile(self.filename_regex)
            out = []
            for name, size in _listing(where):
                m = rx.match(name)
                if m:
                    g = m.groupdict()
                    remote = url + name if em_disco(where) else ""
                    out.append(FileEntry(g["variable"], g["table"], g.get("period"), name,
                                         where + name, size, remote))
            self._files[run] = sorted(out, key=lambda f: (f.variable, f.table, f.filename))
        return self._files[run]

    def latest_run(self) -> str:
        for run in reversed(self.runs()):
            try:
                if self.files(run):
                    return run
            except SubsetError:
                continue
        raise SubsetError(f"nenhuma rodada com arquivos da fonte {self.name}")


def _read_yaml_sources(path: str) -> dict:
    if not os.path.exists(path):
        raise SubsetError(f"arquivo de fontes não encontrado: {path}")
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    if not isinstance(cfg, dict):
        raise SubsetError(f"{path}: o arquivo de fontes deve ter as seções defaults e sources")
    return cfg


def _raw_sources(path: str) -> dict:
    """Fontes do YAML, já com os defaults do próprio arquivo: nome -> dict, ou None para
    `fonte: null` (que, num arquivo do usuário, tira a fonte do pacote)."""
    cfg = _read_yaml_sources(path)
    defaults = cfg.get("defaults", {}) or {}
    return {name: None if s is None else {**defaults, **s}
            for name, s in (cfg.get("sources") or {}).items()}


def _disco_list(v) -> list:
    if not v:
        return []
    return [str(v)] if isinstance(v, str) else [str(x) for x in v]


def _sem_disco_alheio(fonte: dict, escrito: dict) -> dict:
    """Uma fonte que troca o servidor (base_url) sem dizer o disco não herda o disco do
    SisMOM, que espelha o servidor do pacote, não o dela."""
    if "base_url" in escrito and "disco" not in escrito:
        fonte = {**fonte, "disco": []}
    return fonte


def load_sources(path: str) -> dict[str, Source]:
    """Lê as fontes. Um YAML que não é o do pacote se SOMA ao do pacote: fontes novas são
    acrescentadas e as de mesmo nome são ajustadas campo a campo (só os campos que o
    arquivo traz, na fonte ou nos seus defaults, mudam). `fonte: null` tira uma fonte do pacote, e `substituir: true` no
    topo do arquivo faz ele valer sozinho, como até a v1.16."""
    cfg = _read_yaml_sources(path)
    user = _raw_sources(path)
    merge = (os.path.abspath(path) != os.path.abspath(PACKAGE_SOURCES)
             and not cfg.get("substituir") and os.path.exists(PACKAGE_SOURCES))
    raw = dict(_raw_sources(PACKAGE_SOURCES)) if merge else {}
    for name, s in user.items():
        if s is None:
            raw.pop(name, None)
        elif merge and name in raw:
            # campos escritos na fonte (e os defaults do arquivo do usuário) por cima dos do pacote
            raw[name] = _sem_disco_alheio({**raw[name], **s}, s)
        elif merge:  # fonte nova: herda os defaults do pacote (servidor e padrão de nomes)
            pkg_defaults = _read_yaml_sources(PACKAGE_SOURCES).get("defaults", {}) or {}
            raw[name] = _sem_disco_alheio({**pkg_defaults, **s}, s)
        else:
            raw[name] = s
    out = {}
    for name, s in raw.items():
        missing = [k for k in ("path", "base_url", "filename_regex") if not s.get(k)]
        if missing:
            raise SubsetError(f"fonte '{name}' sem {', '.join(missing)}"
                              + (f" em {path}" if name in user else f" em {PACKAGE_SOURCES}"))
        rx = re.compile(s["filename_regex"])
        if not {"variable", "table"} <= set(rx.groupindex):
            raise SubsetError(f"filename_regex da fonte '{name}' precisa dos grupos variable e table")
        base = s["base_url"].rstrip("/") + "/"
        out[name] = Source(
            name=name, path=s["path"], base_url=base,
            runs_url=(s.get("runs_url") or base).rstrip("/") + "/",
            run_regex=s.get("run_regex", r"\d{10}"), filename_regex=s["filename_regex"],
            description=s.get("description", ""),
            acumulacao=dict(s.get("acumulacao") or {}),
            disco=_disco_list(s.get("disco")),
        )
    if not out:
        raise SubsetError(f"nenhuma fonte em {path}")
    return out


def parse_run(value: str, source: Source) -> str:
    v = (value or "latest").strip()
    if v.lower() in ("latest", "ultima", "última"):
        return source.latest_run()
    digits = re.sub(r"\D", "", v)
    if len(digits) == 8:
        digits += "00"
    if len(digits) != 10:
        raise SubsetError(f"rodada inválida: {value!r} (use 2026121500, 2026-12-15 ou latest)")
    return digits


def pick_files(source: Source, run: str, spec: str, table: str | None,
               start=None, end=None) -> list[FileEntry]:
    """Arquivos de uma variável ('tas' ou 'tas:day'); vários se o período for dividido."""
    var, _, tab = spec.partition(":")
    tab = tab or table
    files = source.files(run)
    if not files:
        raise SubsetError(f"rodada {run} não tem arquivos da fonte {source.name} ({source.run_url(run)})")
    cand = [f for f in files if f.variable == var]
    if not cand:
        raise SubsetError(f"variável '{var}' não existe em {source.name}/{run}. Disponíveis: "
                          + ", ".join(sorted({f.variable for f in files})))
    tables = sorted({f.table for f in cand})
    if tab:
        cand = [f for f in cand if f.table == tab]
        if not cand:
            raise SubsetError(f"'{var}' não tem a tabela '{tab}'. Opções: {', '.join(tables)}")
    elif len(tables) > 1:
        raise SubsetError(f"'{var}' existe em mais de uma tabela ({', '.join(tables)}); "
                          f"use --var {var}:{tables[0]} ou --table")
    if start is not None or end is not None:
        keep = []
        for f in cand:
            r = f.period_range()
            if r is None or ((end is None or r[0] <= end) and (start is None or r[1] >= start)):
                keep.append(f)
        cand = keep or cand
    return cand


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
    axes: dict           # "T"/"Z"/"Y"/"X" -> nome da dimensão
    times: pd.DatetimeIndex | None
    aux: dict            # variáveis auxiliares pequenas (ex.: time_bnds)
    dim_sizes: dict
    chunk_index: dict    # offset lógico -> (byte_offset, size, filter_mask) ou None (bloco não gravado)
    validator: str = ""  # ETag/Last-Modified do arquivo quando os metadados foram lidos

    @property
    def fast_path(self) -> bool:
        return set(self.filters) <= {"gzip", "shuffle", "fletcher32"} and all(
            v[2] == 0 for v in self.chunk_index.values() if v is not None)

    @property
    def n_chunks(self) -> int:
        return int(np.prod([-(-n // c) for n, c in zip(self.shape, self.chunks)])) if self.shape else 1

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
        if isinstance(v, bytes):
            v = v.decode("utf-8", errors="replace")
        out[k] = v
    return out


def _open_remote(url: str, block_size: int = 2**20, cache_type: str = "readahead"):
    """Abre para leitura um arquivo do servidor (por blocos, via HTTP Range) ou do disco."""
    if em_disco(url):
        return open(url, "rb")
    return filesystem().open(url, mode="rb", block_size=block_size, cache_type=cache_type)


_VALIDATORS: dict = {}


def _validator(url: str) -> str:
    """ETag (ou Last-Modified + tamanho) do arquivo no servidor: uma requisição HEAD.
    No disco, a data de modificação e o tamanho."""
    if em_disco(url):  # no disco: data de modificação + tamanho (sempre atual)
        st = os.stat(url)
        return f"{st.st_mtime_ns}|{st.st_size}"
    if url not in _VALIDATORS:
        info = retry(filesystem().info, url)
        _VALIDATORS[url] = str(info.get("ETag") or f"{info.get('Last-Modified')}|{info.get('size')}")
    return _VALIDATORS[url]


def _filter_names(dset) -> list[str]:
    plist = dset.id.get_create_plist()
    names = {h5py.h5z.FILTER_DEFLATE: "gzip", h5py.h5z.FILTER_SHUFFLE: "shuffle",
             h5py.h5z.FILTER_FLETCHER32: "fletcher32"}
    return [names.get(plist.get_filter(i)[0], f"filter{plist.get_filter(i)[0]}")
            for i in range(plist.get_nfilters())]


def _chunk_index(dset) -> dict:
    """Índice completo de blocos (percorre a árvore B inteira; lento em arquivos grandes)."""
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


def _detect_axes(dims, cattrs) -> dict:
    axes = {}
    for d in dims:
        a = cattrs.get(d, {})
        units = str(a.get("units", "")).lower().replace(" ", "")
        std = str(a.get("standard_name", "")).lower()
        axis = str(a.get("axis", "")).upper()
        if "T" not in axes and (d == "time" or axis == "T" or "since" in units):
            axes["T"] = d
        elif "Y" not in axes and (units in LAT_UNITS or std == "latitude" or axis == "Y"
                                  or d in ("lat", "latitude")):
            axes["Y"] = d
        elif "X" not in axes and (units in LON_UNITS or std == "longitude" or axis == "X"
                                  or d in ("lon", "longitude")):
            axes["X"] = d
        elif "Z" not in axes and (axis == "Z" or d in LEVEL_NAMES or "positive" in a
                                  or std in ("air_pressure", "depth", "height")):
            axes["Z"] = d
    return axes


def load_meta(url: str, variable: str) -> VarMeta:
    """Metadados de uma variável remota, do cache local quando o arquivo não mudou."""
    ver = _validator(url)
    key = f"{url}|{variable}"
    hit = cache_get("meta", key)
    if hit is not None and hit["meta"].validator == ver:
        meta = hit["meta"]
        ck = cache_get("blocos", key)
        if ck is not None and ck.get("validator") == ver:
            meta.chunk_index.update(ck["index"])
        return meta
    with h5_lock():
        meta = retry(_load_meta, url, variable)
    meta.validator = ver
    cache_put("meta", key, {"meta": meta})
    return meta


def _save_chunks(meta: VarMeta):
    cache_put("blocos", f"{meta.url}|{meta.name}", {"validator": meta.validator, "index": meta.chunk_index})


def ensure_chunks(meta: VarMeta, coords: list[tuple]):
    """Garante no índice a posição dos blocos pedidos. Em vez de percorrer a árvore B
    inteira (milhares de leituras pequenas num arquivo de dezenas de GB), consulta só
    os blocos necessários; o resultado vai para o cache."""
    missing = [c for c in coords if c not in meta.chunk_index]
    if not missing:
        return
    with h5_lock():
        retry(_lookup_chunks, meta, missing)
    _save_chunks(meta)


def _lookup_chunks(meta: VarMeta, missing: list[tuple]):
    # blocos pequenos (64 KB) e cache LRU: os nós da árvore B ficam espalhados pelo arquivo
    with _open_remote(meta.url, 2**16, "blockcache") as f, h5py.File(f, "r") as h:
        d = h[meta.name]
        if d.chunks is None or len(missing) > 0.5 * meta.n_chunks:
            meta.chunk_index.update(_chunk_index(d))
            for c in missing:
                meta.chunk_index.setdefault(c, None)
            return
        for c in missing:
            try:
                i = d.id.get_chunk_info_by_coord(c)
                ok = i.byte_offset is not None and i.size
                meta.chunk_index[c] = (i.byte_offset, i.size, i.filter_mask) if ok else None
            except (KeyError, ValueError, RuntimeError):
                meta.chunk_index[c] = None  # bloco nunca gravado: só valor de preenchimento


def _load_meta(url: str, variable: str) -> VarMeta:
    from xarray.coding.times import decode_cf_datetime

    with _open_remote(url, 2**18, "blockcache") as f:
        if f.read(4) != b"\x89HDF":
            raise SubsetError(f"{url} não é NetCDF4/HDF5; este script só recorta NetCDF4")
        f.seek(0)
        with h5py.File(f, "r") as h:
            if variable not in h:
                cands = [k for k, v in h.items() if isinstance(v, h5py.Dataset) and v.ndim >= 2]
                if len(cands) != 1:
                    raise SubsetError(f"variável {variable} não está no arquivo")
                variable = cands[0]
            d = h[variable]
            dims = [dl[0].name.lstrip("/") if len(dl) else f"dim{i}" for i, dl in enumerate(d.dims)]
            coords, cattrs, cdtypes = {}, {}, {}
            for dim in dims:
                if dim in h:
                    coords[dim] = h[dim][()]
                    cattrs[dim] = _clean_attrs(h[dim].attrs)
                    cdtypes[dim] = h[dim].dtype
            axes = _detect_axes(dims, cattrs)
            times = None
            if "T" in axes and axes["T"] in coords:
                ta = cattrs[axes["T"]]
                times = pd.DatetimeIndex(
                    decode_cf_datetime(coords[axes["T"]], ta.get("units"), ta.get("calendar")))
            aux, dim_sizes = {}, {}
            for k, v in h.items():
                if (isinstance(v, h5py.Dataset) and k != variable and k not in dims
                        and 0 < v.ndim <= 2 and v.size < 2_000_000 and len(v.dims[0])):
                    vd = [dl[0].name.lstrip("/") for dl in v.dims if len(dl)]
                    if len(vd) == v.ndim and set(vd) & set(dims):
                        aux[k] = (tuple(vd), v[()], _clean_attrs(v.attrs), v.dtype)
                        for dn, n in zip(vd, v.shape):
                            dim_sizes[dn] = n
            return VarMeta(
                url=url, name=variable, dims=tuple(dims), shape=d.shape,
                chunks=d.chunks or d.shape, dtype=d.dtype, filters=_filter_names(d),
                attrs=_clean_attrs(d.attrs), global_attrs=_clean_attrs(h.attrs),
                coords=coords, coord_attrs=cattrs, coord_dtypes=cdtypes, axes=axes,
                times=times, aux=aux, dim_sizes=dim_sizes,
                chunk_index=_chunk_index(d) if d.chunks is None else {},
            )


# --------------------------------------------------------------- seleção ---

@dataclass
class Query:
    lat_min: float | None = None
    lat_max: float | None = None
    lon_min: float | None = None
    lon_max: float | None = None
    start: pd.Timestamp | None = None
    end: pd.Timestamp | None = None
    step: int = 1
    levels: list | None = None
    level_range: tuple | None = None


def _lat_idx(values, lo, hi):
    if lo is None and hi is None:
        return np.arange(len(values))
    lo = -np.inf if lo is None else lo
    hi = np.inf if hi is None else hi
    if lo > hi:
        lo, hi = hi, lo
    idx = np.nonzero((values >= lo) & (values <= hi))[0]
    if idx.size == 0:  # caixa menor que a grade: ponto mais próximo
        c = (lo + hi) / 2 if np.isfinite(lo) and np.isfinite(hi) else (lo if np.isfinite(lo) else hi)
        step = np.abs(np.diff(values)).max() if len(values) > 1 else 1
        if c < values.min() - step or c > values.max() + step:
            raise SubsetError(f"latitude fora do domínio ({values.min():.2f} a {values.max():.2f})")
        idx = np.array([int(np.abs(values - c).argmin())])
    return idx


def _lon_idx(values, lo, hi):
    """Índices de longitude em qualquer convenção (−180..180, 0..360, −280..80),
    inclusive caixas que cruzam a linha de data. Devolve (índices, novos valores)."""
    if lo is None and hi is None:
        return np.arange(len(values)), None
    if lo is None or hi is None:
        raise SubsetError("informe as duas longitudes (mínima e máxima)")
    width = (hi - lo) % 360.0
    if width == 0 and hi != lo:
        width = 360.0
    d = (values - lo) % 360.0
    idx = np.nonzero(d <= width + 1e-9)[0]
    if idx.size == 0:
        c = (width / 2.0)
        dist = np.minimum(np.abs(d - c), 360.0 - np.abs(d - c))
        step = np.abs(np.diff(values)).max() if len(values) > 1 else 1
        if dist.min() > step:
            raise SubsetError(f"longitude fora do domínio ({values.min():.2f} a {values.max():.2f})")
        idx = np.array([int(dist.argmin())])
    idx = idx[np.argsort(d[idx], kind="stable")]
    return idx, lo + d[idx]


def build_selection(meta: VarMeta, q: Query):
    """Índices por dimensão + valores novos de longitude (para manter a ordem contínua)."""
    out, new_lon = [], None
    for dim, n in zip(meta.dims, meta.shape):
        ax = next((a for a, d in meta.axes.items() if d == dim), None)
        vals = meta.coords.get(dim)
        if ax == "Y" and vals is not None:
            out.append(_lat_idx(vals, q.lat_min, q.lat_max))
        elif ax == "X" and vals is not None:
            idx, new_lon = _lon_idx(vals, q.lon_min, q.lon_max)
            if new_lon is not None:
                # mantém a convenção do arquivo quando a caixa não cruza a borda
                if np.all(np.diff(idx) > 0):
                    new_lon = None
            out.append(idx)
        elif ax == "T" and meta.times is not None:
            t, mask = meta.times, np.ones(n, bool)
            if q.start is not None:
                mask &= t >= q.start
            if q.end is not None:
                mask &= t <= q.end
            out.append(np.nonzero(mask)[0])
        elif ax == "Z" and vals is not None and (q.levels or q.level_range):
            if q.levels:
                idx = []
                for lv in q.levels:
                    hit = np.nonzero(np.isclose(vals, lv, rtol=1e-4, atol=0.01))[0]
                    if hit.size == 0:
                        raise SubsetError(f"nível {lv:g} não existe; disponíveis: "
                                          + ", ".join(f"{v:g}" for v in vals))
                    idx.append(hit[0])
                idx = np.array(sorted(set(idx)))
            else:
                lo, hi = sorted(q.level_range)
                idx = np.nonzero((vals >= lo) & (vals <= hi))[0]
                if idx.size == 0:
                    raise SubsetError(f"nenhum nível entre {lo:g} e {hi:g}; disponíveis: "
                                      + ", ".join(f"{v:g}" for v in vals))
            out.append(idx)
        else:
            out.append(np.arange(n))
    return out, new_lon


def needed_chunks(meta, sel) -> list[tuple]:
    per_dim = [sorted({int(i) // c * c for i in idx}) for idx, c in zip(sel, meta.chunks)]
    coords = [tuple(p) for p in product(*per_dim)]
    ensure_chunks(meta, coords)
    return [c for c in coords if meta.chunk_index.get(c) is not None]


def remote_bytes(meta, sel) -> int:
    return sum(meta.chunk_index[c][1] for c in needed_chunks(meta, sel))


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


class Progress:
    def __init__(self, total, quiet):
        # barra de progresso só no terminal; em arquivo de log fica só a linha final
        self.total, self.done, self.t0 = total, 0, time.time()
        self.quiet = quiet or not sys.stderr.isatty()

    def add(self, n):
        self.done += n
        if not self.quiet:
            rate = self.done / 1e6 / max(time.time() - self.t0, 1e-6)
            print(f"\r  {self.done/1e6:,.0f} / {self.total/1e6:,.0f} MB  ({rate:.1f} MB/s)   ",
                  end="", file=sys.stderr, flush=True)

    def close(self):
        if not self.quiet:
            print(file=sys.stderr)


def write_subset(parts, out_path, *, concurrency=None, batch=None, mem_budget=None, complevel=4,
                 quiet=False, note=""):
    """parts: lista de (VarMeta, seleção, novos_lon). Concatena no eixo do tempo.
    concurrency, batch e mem_budget (bytes) vêm do ajuste ao hardware quando não são dados."""
    tn = tuning()
    concurrency = concurrency or tn.concurrency
    mem_budget = mem_budget or tn.mem_budget
    import netCDF4

    meta0, sel0, new_lon = parts[0]
    tdim = meta0.axes.get("T")
    tpos = meta0.dims.index(tdim) if tdim in meta0.dims else None
    sizes = [len(i) for i in sel0]
    if tpos is not None:
        sizes[tpos] = sum(len(s[tpos]) for _, s, _ in parts)
    prog = Progress(sum(remote_bytes(m, s) for m, s, _ in parts), quiet)

    tmp = out_path + ".part"
    with HDF_LOCK:
        nc = netCDF4.Dataset(tmp, "w", format="NETCDF4")
    try:
        with HDF_LOCK:
            g = dict(meta0.global_attrs)
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            g["history"] = (f"{stamp}: recorte gerado por sismom_subset.py {note}".strip()
                            + (f"\n{g['history']}" if "history" in g else ""))
            g["source_url"] = " ".join(m.url for m, _, _ in parts)
            nc.setncatts(g)

            for dim, n in zip(meta0.dims, sizes):
                nc.createDimension(dim, n)
            for dim, idx in zip(meta0.dims, sel0):
                if dim not in meta0.coords:
                    continue
                cv = nc.createVariable(dim, meta0.coord_dtypes[dim].newbyteorder("="), (dim,))
                cv.setncatts({k: v for k, v in meta0.coord_attrs[dim].items() if k != "_FillValue"})
                if dim == tdim and len(parts) > 1:
                    a = meta0.coord_attrs[dim]
                    tv = np.concatenate([m.times[s[tpos]].to_pydatetime() for m, s, _ in parts])
                    cv[:] = netCDF4.date2num(list(tv), a.get("units"), a.get("calendar", "standard"))
                elif dim == meta0.axes.get("X") and new_lon is not None:
                    cv[:] = new_lon
                else:
                    cv[:] = meta0.coords[dim][idx]

            # auxiliares (time_bnds etc.), só quando há um arquivo
            if len(parts) == 1:
                for name, (vd, data, attrs, dt) in meta0.aux.items():
                    for dn in vd:
                        if dn not in nc.dimensions:
                            nc.createDimension(dn, meta0.dim_sizes[dn])
                    key = tuple(sel0[meta0.dims.index(dn)] if dn in meta0.dims else slice(None)
                                for dn in vd)
                    av = nc.createVariable(name, dt.newbyteorder("="), vd)
                    av.setncatts({k: v for k, v in attrs.items() if k != "_FillValue"})
                    av[:] = data[np.ix_(*[k if isinstance(k, np.ndarray) else np.arange(data.shape[i])
                                          for i, k in enumerate(key)])]

            out_chunks = tuple(1 if d in (tdim, meta0.axes.get("Z")) else n
                               for d, n in zip(meta0.dims, sizes))
            var = nc.createVariable(meta0.name, meta0.dtype.newbyteorder("="), meta0.dims,
                                    zlib=complevel > 0, complevel=max(1, complevel),
                                    chunksizes=out_chunks, fill_value=meta0.fill_value)
            var.setncatts({k: v for k, v in meta0.attrs.items() if k != "_FillValue"})

        toff = 0
        for meta, sel, _ in parts:
            offs = [toff if i == tpos else 0 for i in range(len(sel))]
            if meta.fast_path:
                _copy_fast(meta, sel, offs, var, concurrency,
                           batch or batch_for(meta, concurrency, mem_budget), prog)
            else:
                _copy_h5py(meta, sel, offs, var, prog)
            if tpos is not None:
                toff += len(sel[tpos])
    finally:
        with HDF_LOCK:
            nc.close()
    prog.close()
    os.replace(tmp, out_path)


def _fetch_ranges(url: str, starts: list, ends: list, concurrency: int) -> list[bytes]:
    """Baixa vários trechos em paralelo; os que falham (conexão derrubada etc.) são
    pedidos de novo, com espera crescente. No disco, lê os trechos com pread, em paralelo."""
    if em_disco(url):
        return _read_ranges_local(url, starts, ends, concurrency)
    fs = filesystem()
    raws = fs.cat_ranges([url] * len(starts), starts, ends, batch_size=concurrency, on_error="return")
    for k in range(RETRIES):
        bad = [i for i, r in enumerate(raws) if isinstance(r, BaseException)]
        if not bad:
            return raws
        if k == RETRIES - 1 or not all(_transient(raws[i]) or "disconnect" in str(raws[i]).lower()
                                       for i in bad):
            raise SubsetError(f"falha ao ler {len(bad)} bloco(s) de {url}: {raws[bad[0]]}")
        time.sleep(1.5 * 2 ** k)
        again = fs.cat_ranges([url] * len(bad), [starts[i] for i in bad], [ends[i] for i in bad],
                              batch_size=max(1, concurrency // 2), on_error="return")
        for i, r in zip(bad, again):
            raws[i] = r
    return raws


def _read_ranges_local(path: str, starts: list, ends: list, concurrency: int) -> list[bytes]:
    from concurrent.futures import ThreadPoolExecutor

    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        with ThreadPoolExecutor(max(1, min(concurrency, len(starts)))) as ex:
            return list(ex.map(lambda se: _read_range(path, fd, *se), zip(starts, ends)))
    finally:
        os.close(fd)


def _read_range(path: str, fd: int, start: int, end: int) -> bytes:
    """Bytes [start, end) do arquivo. pread não mexe na posição do descritor, então as
    threads dividem o mesmo; sem pread (Windows), cada trecho abre o arquivo."""
    if not hasattr(os, "pread"):
        with open(path, "rb") as fh:
            fh.seek(start)
            data = fh.read(end - start)
    else:
        parts, pos = [], start
        while pos < end:
            b = os.pread(fd, end - pos, pos)
            if not b:
                break
            parts.append(b)
            pos += len(b)
        data = b"".join(parts)
    if len(data) != end - start:
        raise SubsetError(f"{path}: arquivo terminou antes do esperado (truncado ou sendo gravado?)")
    return data


_DECODER = None


def _decoder():
    """Threads para descomprimir blocos (zlib libera o GIL)."""
    global _DECODER
    if _DECODER is None:
        from concurrent.futures import ThreadPoolExecutor
        _DECODER = ThreadPoolExecutor(tuning().decoders)
    return _DECODER


def _copy_fast(meta, sel, offs, var, concurrency, batch, prog):
    """Lê os blocos em lotes, com o lote seguinte sendo baixado enquanto o atual é
    descomprimido e gravado (pipeline rede x CPU x disco)."""
    from concurrent.futures import ThreadPoolExecutor

    chunks = needed_chunks(meta, sel)
    batches = [chunks[b:b + batch] for b in range(0, len(chunks), batch)]
    if not batches:
        return

    def fetch(part):
        starts = [meta.chunk_index[c][0] for c in part]
        ends = [s + meta.chunk_index[c][1] for s, c in zip(starts, part)]
        return part, starts, ends, _fetch_ranges(meta.url, starts, ends, concurrency)

    with ThreadPoolExecutor(1) as net:
        fut = net.submit(fetch, batches[0])
        for k in range(len(batches)):
            part, starts, ends, raws = fut.result()
            if k + 1 < len(batches):
                fut = net.submit(fetch, batches[k + 1])
            arrs = list(_decoder().map(lambda r: _decode_chunk(r, meta), raws))
            with HDF_LOCK:
                for coff, arr in zip(part, arrs):
                    inner, outer = [], []
                    for idx, o, c, off in zip(sel, coff, meta.chunks, offs):
                        m = (idx >= o) & (idx < o + c)
                        outer.append(np.nonzero(m)[0] + off)
                        inner.append(idx[m] - o)
                    _assign(var, outer, arr[np.ix_(*inner)])
            prog.add(sum(e - s for s, e in zip(starts, ends)))


def _copy_h5py(meta, sel, offs, var, prog):
    """Caminho genérico (filtros não suportados): lê pelo h5py, fatia a fatia."""
    with h5_lock(), _open_remote(meta.url) as f, h5py.File(f, "r") as h:
        d, first, rest = h[meta.name], sel[0], sel[1:]
        lo = [int(i.min()) for i in rest]
        sl = tuple(slice(a, int(i.max()) + 1) for a, i in zip(lo, rest))
        for k, i in enumerate(first):
            block = d[(int(i),) + sl]
            if rest:
                block = block[np.ix_(*[ix - a for ix, a in zip(rest, lo)])]
            var[(k + offs[0],) + (slice(None),) * len(rest)] = block
            prog.add(block.nbytes)


# ===================================================== conversão de formato ===
# NetCDF -> binário (GrADS, bruto) e GIS (GeoTIFF, ASCII Grid, ASCII com cabeçalho, CSV, GeoJSON).
# Também disponível sozinho em sismom_convert.py.

FORMATS = ("nc", "grads", "bin", "tif", "cog", "asc", "txt", "csv", "geojson", "xml", "wms", "png", "pnggeo")
DESCRIPTIONS = {
    "nc": "NetCDF4 (o próprio recorte)",
    "grads": "binário GrADS (.bin + .ctl)",
    "bin": "binário bruto float32 (_raw.bin + _raw.json)",
    "tif": "GeoTIFF, uma imagem por tempo/nível (requer rasterio)",
    "cog": "Cloud Optimized GeoTIFF, uma imagem por tempo/nível (requer rasterio)",
    "asc": "Esri ASCII Grid (.asc + .prj + .aux.xml), um por tempo/nível, para GIS",
    "txt": "ASCII com cabeçalho completo da grade, todos os tempos/níveis num arquivo",
    "csv": "tabela longa (time, nível, lat, lon, valor) com a grade no cabeçalho '#'",
    "geojson": "pontos de grade em GeoJSON",
    "xml": "metadados ISO 19115/19139, um .xml por tempo/nível",
    "wms": "pasta pronta para WMS: COGs + XML + mapfile MapServer + ImageMosaic/SLD do GeoServer",
    "png": "mapa PNG por tempo/nível, com título, escala de cores, costa e fronteiras (requer matplotlib)",
    "pnggeo": "PNG georreferenciado (.pgw + .prj) por tempo/nível, para sobrepor em GIS/WebGIS, + legenda",
}
WGS84_WKT = ('GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
             'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433],AUTHORITY["EPSG","4326"]]')


class ConvertError(Exception):
    pass


# ------------------------------------------------------------ leitura ---

EAGER_BYTES = 256 * 2**20  # recortes até este tamanho são carregados inteiros (mais rápido)


class _Slab:
    """Acesso a (time, z, lat, lon) lendo do disco só o pedaço indexado. Usado quando o
    recorte é grande demais para a memória: f.data[it, iz] lê uma grade por vez."""

    def __init__(self, da):
        self.da = da
        self.shape = tuple(int(n) for n in da.shape)
        self.ndim = len(self.shape)
        self.dtype = np.dtype("f4")
        self.nbytes = int(np.prod(self.shape)) * 4

    def __getitem__(self, key):
        return np.asarray(self.da[key].values, dtype="f4")

    def __array__(self, dtype=None, copy=None):  # leitura inteira: só por quem pediu
        return np.asarray(self.da.values, dtype=dtype or "f4")


class Field:
    """Variável principal de um NetCDF, já organizada como (time, z, lat, lon).
    f.data[it, iz] devolve uma grade (lat, lon) em float32, com NaN onde não há dado;
    recortes grandes não são carregados inteiros na memória."""

    def __init__(self, path: str, var: str | None = None):
        ds = xr.open_dataset(path, mask_and_scale=True)
        self.path, self.ds = path, ds
        if var is None:
            cands = [v for v in ds.data_vars
                     if not v.endswith(("_bnds", "_bounds")) and ds[v].ndim >= 2]
            if not cands:
                raise ConvertError(f"{path}: nenhuma variável com 2 ou mais dimensões")
            var = max(cands, key=lambda v: ds[v].ndim * 10**12 + ds[v].size)
        if var not in ds:
            raise ConvertError(f"variável {var} não está em {path}")
        da = ds[var]
        self.name = var
        self.attrs = dict(da.attrs)
        self.long_name = str(da.attrs.get("long_name") or da.attrs.get("standard_name") or var)
        self.units = str(da.attrs.get("units") or "")

        axes = self._axes(da)
        if "Y" not in axes or "X" not in axes:
            raise ConvertError(f"{var}: não encontrei latitude/longitude 1D nas dimensões {da.dims}")
        extra = [d for d in da.dims if d not in axes.values()]
        for d in extra:  # dimensões extras de tamanho 1 são descartadas
            if da.sizes[d] != 1:
                raise ConvertError(f"{var}: dimensão '{d}' não suportada (tamanho {da.sizes[d]})")
            da = da.isel({d: 0})
        if "T" not in axes:
            da = da.expand_dims("time")
            axes["T"] = "time"
        if "Z" not in axes:
            da = da.expand_dims("__z")
            axes["Z"] = "__z"
        self.tdim, self.zdim, self.ydim, self.xdim = axes["T"], axes["Z"], axes["Y"], axes["X"]
        da = da.transpose(self.tdim, self.zdim, self.ydim, self.xdim)

        lat = np.asarray(da[self.ydim].values, dtype="f8")
        lon = np.asarray(da[self.xdim].values, dtype="f8")
        if lat.size > 1 and lat[0] > lat[-1]:  # sul -> norte
            da, lat = da.isel({self.ydim: slice(None, None, -1)}), lat[::-1]
        if lon.size and lon.min() > 180:     # 0..360 -> -180..180 quando não cruza Greenwich
            lon = lon - 360.0
        self.lat, self.lon = lat, lon
        nbytes = int(np.prod(da.shape)) * 4
        self.data = (np.asarray(da.values, dtype="f4") if nbytes <= EAGER_BYTES
                     else _Slab(da))  # NaN onde não há dado
        self.has_z = self.zdim != "__z"
        self.levels = np.asarray(da[self.zdim].values, dtype="f8") if self.has_z else None
        self.level_units = str(ds[self.zdim].attrs.get("units", "")) if self.has_z else ""
        tv = da[self.tdim].values if self.tdim in da.coords else None
        self.times = _time_index(tv)
        self.calendar = getattr(self.times, "calendar", "standard") if self.times is not None else None
        self.fixed = str(ds.attrs.get("table_id", "")).lower().endswith("fx") or (
            self.times is not None and len(self.times) == 1 and self.times[0].year < 1960)

    @staticmethod
    def _axes(da) -> dict:
        axes = {}
        for d in da.dims:
            c = da[d] if d in da.coords else None
            a = c.attrs if c is not None else {}
            units = str(a.get("units", "")).lower().replace(" ", "")
            std = str(a.get("standard_name", "")).lower()
            axis = str(a.get("axis", "")).upper()
            is_time = c is not None and np.issubdtype(c.dtype, np.datetime64)
            if "T" not in axes and (d == "time" or axis == "T" or is_time):
                axes["T"] = d
            elif "Y" not in axes and (units in LAT_UNITS or std == "latitude" or axis == "Y"
                                      or d in ("lat", "latitude")):
                axes["Y"] = d
            elif "X" not in axes and (units in LON_UNITS or std == "longitude" or axis == "X"
                                      or d in ("lon", "longitude")):
                axes["X"] = d
            elif "Z" not in axes and (axis == "Z" or d in LEVEL_NAMES or "positive" in a):
                axes["Z"] = d
        return axes

    # rótulos -------------------------------------------------------------
    @property
    def nt(self):
        return self.data.shape[0]

    @property
    def nz(self):
        return self.data.shape[1]

    def time_label(self, it: int) -> str:
        if self.times is None or self.fixed:
            return "fixo" if self.nt == 1 else f"t{it:04d}"
        t = self.times[it]
        return f"{t:%Y%m%d%H%M}" if t.minute else f"{t:%Y%m%d%H}"

    def level_label(self, iz: int) -> str:
        if not self.has_z:
            return ""
        v = self.levels[iz]
        return f"{v:g}".replace(".", "p")

    def slices(self):
        for it in range(self.nt):
            for iz in range(self.nz):
                yield it, iz, self.data[it, iz]

    def spacing(self, a: np.ndarray, name: str):
        if a.size < 2:
            return 1.0, True
        d = np.diff(a)
        step = float(np.mean(d))
        regular = np.allclose(d, step, rtol=1e-3, atol=1e-6)
        return step, regular


def _regular_grid(f: Field, fmt: str):
    """Para formatos raster: devolve (grade(it, iz), lat, lon, dx, dy), em que grade(it, iz)
    lê uma grade por vez numa malha regular. Se a grade não for regular (ex.: latitude
    gaussiana do BESM), interpola linearmente só na latitude e avisa."""
    lat, lon = f.lat, f.lon
    dx, rx = f.spacing(lon, "lon")
    dy, ry = f.spacing(lat, "lat")
    if not rx:
        raise ConvertError(f"{fmt}: a longitude não tem espaçamento regular; use nc, grads, csv ou geojson")
    if ry:
        return (lambda it, iz: f.data[it, iz]), lat, lon, abs(dx), abs(dy)
    new_lat = np.linspace(lat[0], lat[-1], lat.size)
    warnings.warn(f"{fmt}: latitude com espaçamento irregular (grade não uniforme, como a gaussiana do BESM ou a do oceano global); "
                  f"interpolada linearmente para {abs(new_lat[1]-new_lat[0]):.4f}°", stacklevel=3)

    def grid(it, iz):
        src = f.data[it, iz]
        out = np.empty((new_lat.size, lon.size), "f4")
        for ix in range(lon.size):
            col = src[:, ix]
            ok = np.isfinite(col)
            out[:, ix] = (np.interp(new_lat, lat[ok], col[ok], left=np.nan, right=np.nan)
                          if ok.sum() > 1 else np.nan)
        return out

    dy = float(new_lat[1] - new_lat[0]) if new_lat.size > 1 else dy
    return grid, new_lat, lon, abs(dx), abs(dy)


# ------------------------------------------------------ info da grade ---

def grid_info(f: Field, undef=None) -> dict:
    """Descrição completa da grade, usada nos cabeçalhos de txt/geojson/aux.xml."""
    dx, rx = f.spacing(f.lon, "lon")
    dy, ry = f.spacing(f.lat, "lat")
    info = {
        "variavel": f.name, "nome_longo": f.long_name, "unidade": f.units or None,
        "origem": " ".join(os.path.basename(u) for u in str(f.ds.attrs.get("source_url", "")).split())
                  or os.path.basename(f.path),
        "crs": "EPSG:4326 (WGS 84, graus de latitude/longitude)",
        "nx": int(f.lon.size), "ny": int(f.lat.size),
        "lon_min": round(float(f.lon.min()), 6), "lon_max": round(float(f.lon.max()), 6),
        "lat_min": round(float(f.lat.min()), 6), "lat_max": round(float(f.lat.max()), 6),
        "dx": round(abs(dx), 8) if f.lon.size > 1 else None,
        "dy": round(abs(dy), 8) if f.lat.size > 1 else None,
        "grade_regular": bool(rx and ry),
        "referencia": "centro das células",
        "undef": undef,
    }
    if f.times is not None and not f.fixed:
        info["tempos"] = {"n": f.nt, "inicio": f.times[0].isoformat(), "fim": f.times[-1].isoformat(),
                          "passo": _grads_incr(f.times) if f.nt > 1 else None}
    else:
        info["tempos"] = {"n": f.nt, "fixo": True}
    if f.has_z:
        info["niveis"] = {"n": f.nz, "unidade": f.level_units or None,
                          "valores": [float(v) for v in f.levels]}
    if not ry:
        info["lat_valores"] = [round(float(v), 6) for v in f.lat]
    if not rx:
        info["lon_valores"] = [round(float(v), 6) for v in f.lon]
    return info


# ------------------------------------------------------------- GrADS ---

def _time_index(tv):
    """Índice de tempo do Field: DatetimeIndex no calendário padrão; CFTimeIndex nos
    calendários não padrão (360_day, noleap...), que o pandas não representa."""
    if tv is None:
        return None
    tv = np.asarray(tv)
    if np.issubdtype(tv.dtype, np.datetime64):
        return pd.DatetimeIndex(tv)
    if tv.dtype == object and tv.size and all(hasattr(t, "calendar") for t in tv.ravel()):
        return xr.CFTimeIndex(tv.ravel())
    return None


def _step_seconds(times) -> np.ndarray:
    """Intervalos entre tempos consecutivos, em segundos (qualquer calendário)."""
    if times is None or len(times) < 2:
        return np.array([], dtype=int)
    if isinstance(times, pd.DatetimeIndex):
        return np.diff(times.values).astype("timedelta64[s]").astype(int)
    t = list(times)
    return np.array([int((b - a).total_seconds()) for a, b in zip(t[:-1], t[1:])])


def _grads_time(t: pd.Timestamp) -> str:
    mon = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
    return f"{t.hour:02d}:{t.minute:02d}Z{t.day:02d}{mon[t.month-1]}{t.year:04d}"


def _grads_incr(times: pd.DatetimeIndex) -> str:
    if times is None or len(times) < 2:
        return "1dy"
    d = _step_seconds(times) // 60
    step = int(np.median(d))
    if not np.all(d == step):
        if all(27 * 1440 <= x <= 31 * 1440 for x in d):
            return "1mo"
        warnings.warn("tempo com passo irregular; o .ctl usa o passo mediano", stacklevel=3)
    if step % 1440 == 0:
        return f"{step // 1440}dy"
    if step % 60 == 0:
        return f"{step // 60}hr"
    return f"{step}mn"


def _def_axis(name: str, vals: np.ndarray) -> str:
    """Linha xdef/ydef/zdef. zdef sempre em 'levels' (os níveis raramente são lineares)."""
    if name == "zdef":
        return f"zdef {vals.size} levels " + " ".join(f"{v:g}" for v in vals)
    if vals.size == 1:
        return f"{name} 1 levels {vals[0]:.6f}"
    d = np.diff(vals)
    if np.allclose(d, d.mean(), rtol=1e-4, atol=1e-7):
        return f"{name} {vals.size} linear {vals[0]:.6f} {float(d.mean()):.8f}"
    lines, row = [f"{name} {vals.size} levels"], []
    for v in vals:
        row.append(f"{v:.6f}")
        if len(row) == 8:
            lines.append(" ".join(row)); row = []
    if row:
        lines.append(" ".join(row))
    return "\n".join(lines)


def to_grads(f: Field, base: str, undef: float | None = None) -> list[str]:
    undef = float(undef if undef is not None else f.attrs.get("_FillValue", 1e20) or 1e20)
    bin_path, ctl_path = base + ".bin", base + ".ctl"
    _write_slices(f, bin_path, undef)  # ordem (t, z, y, x), y de sul para norte, x de oeste para leste
    gname = "".join(c for c in f.name.lower() if c.isalnum())[:15] or "var"
    if f.times is not None and not f.fixed:
        t0, incr = _grads_time(f.times[0]), _grads_incr(f.times)
    else:
        t0, incr = "00:00Z01JAN2000", "1dy"
    z = (_def_axis("zdef", f.levels) if f.has_z else "zdef 1 levels 1")
    desc = f"{f.long_name}" + (f" [{f.units}]" if f.units else "")
    ctl = [
        f"dset ^{os.path.basename(bin_path)}",
        f"title {desc} - gerado por sismom_subset.py de {grid_info(f)['origem']}",
        f"undef {undef:g}",
        "options little_endian",
        _def_axis("xdef", f.lon),
        _def_axis("ydef", f.lat),
        z,
        f"tdef {f.nt} linear {t0} {incr}",
        "vars 1",
        f"{gname} {f.nz if f.has_z else 0} 99 {desc}",
        "endvars",
    ]
    if f.has_z:
        ctl.insert(1, f"* níveis ({f.level_units}): " + " ".join(f"{v:g}" for v in f.levels))
    cal = f.calendar if f.times is not None and not f.fixed else None
    if cal in ("noleap", "365_day"):
        ctl[3] = "options little_endian 365_day_calendar"
    elif cal not in (None, "standard", "gregorian", "proleptic_gregorian"):
        # o GrADS só conhece o calendário padrão e o de 365 dias: o tdef fica certo no
        # início e no passo, mas as datas mostradas pelo GrADS se afastam das do arquivo
        ctl.insert(1, f"* calendário {cal} no arquivo: o GrADS não o representa; "
                      f"datas do GrADS ≠ datas do NetCDF depois de {f.times[0].isoformat()}")
        warnings.warn(f"calendário {cal}: no GrADS as datas não correspondem às do arquivo", stacklevel=2)
    with open(ctl_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(ctl) + "\n")
    return [ctl_path, bin_path]


# ------------------------------------------------------- binário bruto ---

def _write_slices(f: Field, path: str, undef: float):
    """Grava (t, z, y, x) em float32 little-endian, uma grade por vez."""
    with open(path, "wb") as fh:
        for it in range(f.nt):
            for iz in range(f.nz):
                g = f.data[it, iz]
                np.where(np.isfinite(g), g, undef).astype("<f4").tofile(fh)


def to_bin(f: Field, base: str, undef: float | None = None) -> list[str]:
    undef = float(undef if undef is not None else f.attrs.get("_FillValue", 1e20) or 1e20)
    _write_slices(f, base + "_raw.bin", undef)
    shape = (f.nt,) + ((f.nz,) if f.has_z else ()) + (f.lat.size, f.lon.size)
    meta = {
        "variable": f.name, "long_name": f.long_name, "units": f.units,
        "dtype": "float32", "byte_order": "little_endian", "array_order": "C (último índice varia mais rápido)",
        "dims": ["time"] + (["level"] if f.has_z else []) + ["lat", "lon"],
        "shape": list(shape), "undef": undef,
        "lat": [round(float(x), 6) for x in f.lat], "lon": [round(float(x), 6) for x in f.lon],
        "time": [t.isoformat() for t in f.times] if f.times is not None else None,
        "levels": [float(x) for x in f.levels] if f.has_z else None,
        "level_units": f.level_units or None,
        "source": os.path.basename(f.path),
        "leitura_python": f"np.fromfile('{os.path.basename(base)}_raw.bin', '<f4').reshape({tuple(shape)})",
    }
    with open(base + "_raw.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)
    return [base + "_raw.bin", base + "_raw.json"]


# ------------------------------------------------------------- rasters ---

def _rasterio():
    try:
        import rasterio
        from rasterio.transform import from_origin
    except ImportError:
        raise ConvertError("GeoTIFF/COG/WMS requerem o pacote rasterio (pip install rasterio). "
                           "Sem ele, use o formato asc.")
    return rasterio, from_origin


def _slice_suffix(f: Field, it: int, iz: int) -> str:
    """Sufixo de uma imagem: _AAAAMMDDHH[_nível] (ex.: _2026121500_850, _fixo_9p005)."""
    return f"_{f.time_label(it)}" + (f"_{f.level_label(iz)}" if f.has_z else "")


def _slice_time(f: Field, it: int) -> str:
    return f.times[it].isoformat() if f.times is not None and not f.fixed else "fixo"


def _write_geotiff(path: str, grid: np.ndarray, f: Field, it: int, iz: int, transform,
                   undef: float, cog: bool = False):
    """Grava UMA imagem (um tempo, um nível) como GeoTIFF ou Cloud Optimized GeoTIFF."""
    rasterio, _ = _rasterio()
    ny, nx = grid.shape
    opts = dict(driver="GTiff", height=ny, width=nx, count=1, dtype="float32", crs="EPSG:4326",
                transform=transform, nodata=undef, compress="deflate")
    if cog:
        # driver COG do GDAL: blocos 256x256, overviews internas e cabeçalho no início do arquivo
        opts.update(driver="COG", blocksize=256, overviews="auto", resampling="average",
                    predictor="yes")
    else:
        opts.update(tiled=ny >= 256 and nx >= 256)
    with rasterio.open(path, "w", **opts) as dst:
        dst.write(grid[None])
        tags = {"variable": f.name, "long_name": f.long_name, "units": f.units,
                "time": _slice_time(f, it), "source": grid_info(f)["origem"]}
        if f.has_z:
            tags.update(level=f"{f.levels[iz]:g}", level_units=f.level_units)
        dst.update_tags(**tags)
        dst.update_tags(1, **tags)
        desc = f.time_label(it) + (f" {f.levels[iz]:g} {f.level_units}" if f.has_z else "")
        dst.set_band_description(1, f"{f.name} {desc}")
        if f.units:
            dst.set_band_unit(1, f.units)


def _raster_slices(f: Field, fmt: str, undef: float):
    """Gera (it, iz, grade norte->sul com undef, transform, (lat, lon, dx, dy))."""
    _, from_origin = _rasterio()
    get, lat, lon, dx, dy = _regular_grid(f, fmt)
    transform = from_origin(lon[0] - dx / 2, lat[-1] + dy / 2, dx, dy)
    for it in range(f.nt):
        for iz in range(f.nz):
            grid = get(it, iz)[::-1]  # norte em cima
            yield it, iz, np.where(np.isfinite(grid), grid, undef).astype("f4"), transform, (lat, lon, dx, dy)


def to_tif(f: Field, base: str, undef: float | None = None) -> list[str]:
    """GeoTIFF: uma imagem por tempo e nível (base_AAAAMMDDHH[_nível].tif)."""
    undef = float(undef if undef is not None else -9999.0)
    out = []
    for it, iz, grid, transform, _ in _raster_slices(f, "tif", undef):
        path = base + _slice_suffix(f, it, iz) + ".tif"
        _write_geotiff(path, grid, f, it, iz, transform, undef)
        out.append(path)
    return out


def to_cog(f: Field, base: str, undef: float | None = None) -> list[str]:
    """Cloud Optimized GeoTIFF: uma imagem por tempo e nível (base_AAAAMMDDHH[_nível]_cog.tif)."""
    undef = float(undef if undef is not None else -9999.0)
    out = []
    for it, iz, grid, transform, _ in _raster_slices(f, "cog", undef):
        path = base + _slice_suffix(f, it, iz) + "_cog.tif"
        _write_geotiff(path, grid, f, it, iz, transform, undef, cog=True)
        out.append(path)
    return out


def to_asc(f: Field, base: str, undef: float | None = None) -> list[str]:
    get, lat, lon, dx, dy = _regular_grid(f, "asc")
    undef = float(undef if undef is not None else -9999.0)
    out = []
    for it in range(f.nt):
        for iz in range(f.nz):
            sfx = f"_{f.time_label(it)}" + (f"_{f.level_label(iz)}" if f.has_z else "")
            path = f"{base}{sfx}.asc"
            grid = get(it, iz)[::-1]
            grid = np.where(np.isfinite(grid), grid, undef)
            head = [f"ncols {lon.size}", f"nrows {lat.size}",
                    f"xllcorner {lon[0] - dx / 2:.6f}", f"yllcorner {lat[0] - dy / 2:.6f}"]
            head += ([f"cellsize {dx:.8f}"] if abs(dx - dy) < 1e-6 * max(dx, dy)
                     else [f"dx {dx:.8f}", f"dy {dy:.8f}"])
            head.append(f"NODATA_value {undef:g}")
            with open(path, "w") as fh:
                fh.write("\n".join(head) + "\n")
                np.savetxt(fh, grid, fmt="%.6g")
            with open(path[:-4] + ".prj", "w") as fh:
                fh.write(WGS84_WKT)
            # metadados no padrão GDAL (QGIS mostra em Propriedades > Informação)
            md = {"variavel": f.name, "nome_longo": f.long_name, "unidade": f.units,
                  "tempo": f.times[it].isoformat() if f.times is not None and not f.fixed else "fixo",
                  "origem": os.path.basename(f.path)}
            if f.has_z:
                md.update(nivel=f"{f.levels[iz]:g}", nivel_unidade=f.level_units)
            from xml.sax.saxutils import escape
            items = "".join(f'<MDI key="{k}">{escape(str(v))}</MDI>' for k, v in md.items())
            with open(path + ".aux.xml", "w", encoding="utf-8") as fh:
                fh.write(f"<PAMDataset><Metadata>{items}</Metadata>"
                         f'<PAMRasterBand band="1"><Description>{escape(f.long_name)}</Description>'
                         f"<UnitType>{escape(f.units)}</UnitType><Metadata>{items}</Metadata>"
                         f"</PAMRasterBand></PAMDataset>\n")
            out += [path, path[:-4] + ".prj", path + ".aux.xml"]
    return out


def _grid_header(f: Field, undef, titulo: str) -> list[str]:
    """Linhas '#' com a descrição completa da grade (usadas no txt e no csv)."""
    g = grid_info(f, undef)
    L = [f"# SisMOM - {titulo} gerado por sismom_subset.py",
         f"# origem: {g['origem']}",
         f"# variavel: {g['variavel']}",
         f"# nome_longo: {g['nome_longo']}",
         f"# unidade: {g['unidade'] or '-'}",
         f"# crs: {g['crs']}",
         f"# grade: {'regular' if g['grade_regular'] else 'irregular (ver lat_valores/lon_valores)'}",
         f"# nx (colunas): {g['nx']}",
         f"# ny (linhas): {g['ny']}",
         f"# lon_min: {g['lon_min']}   lon_max: {g['lon_max']}   dx: {g['dx'] if g['dx'] is not None else '- (1 ponto)'}",
         f"# lat_min: {g['lat_min']}   lat_max: {g['lat_max']}   dy: {g['dy'] if g['dy'] is not None else '- (1 ponto)'}",
         "# coordenadas: centro das células",
         f"# undef: {'vazio' if undef is None else f'{undef:g}'}"]
    t = g["tempos"]
    L.append(f"# tempos: {t['n']}" + ("  (campo fixo)" if t.get("fixo") else
                                     f"   inicio: {t['inicio']}   fim: {t['fim']}   passo: {t['passo'] or '-'}"))
    if f.has_z:
        L.append(f"# niveis ({g['niveis']['unidade'] or '-'}): " + " ".join(f"{v:g}" for v in f.levels))
    if not g["grade_regular"]:
        L.append("# lat_valores (N->S): " + " ".join(f"{v:.6f}" for v in f.lat[::-1]))
        L.append("# lon_valores (W->E): " + " ".join(f"{v:.6f}" for v in f.lon))
    return L


def to_txt(f: Field, base: str, undef: float | None = None) -> list[str]:
    """ASCII com cabeçalho completo da grade (linhas '#') e um bloco por tempo/nível.
    Mantém a grade original (sem interpolar); linhas de norte para sul."""
    undef = float(undef if undef is not None else -9999.0)
    g = grid_info(f, undef)
    L = _grid_header(f, undef, "recorte em ASCII")
    L.append("# ordem: linhas de norte para sul (1a linha = lat_max), colunas de oeste para leste")
    L.append(f"# blocos: {f.nt * f.nz}, cada um com {g['ny']} linhas x {g['nx']} colunas, "
             "precedido por uma linha '# bloco ...'")
    path = base + ".txt"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
        k = 0
        for it in range(f.nt):
            for iz in range(f.nz):
                k += 1
                lab = [f"# bloco {k}"]
                if f.times is not None and not f.fixed:
                    lab.append(f"tempo: {f.times[it].isoformat()}")
                if f.has_z:
                    lab.append(f"nivel: {f.levels[iz]:g} {f.level_units}")
                fh.write("   ".join(lab) + "\n")
                grid = f.data[it, iz][::-1]
                np.savetxt(fh, np.where(np.isfinite(grid), grid, undef), fmt="%.6g")
    return [path]


# ------------------------------------------------------------- tabelas ---

CSV_HEADER = True  # linhas '#' com a grade antes da linha de colunas (--csv-sem-cabecalho desliga)


def to_csv(f: Field, base: str, undef: float | None = None) -> list[str]:
    """Tabela longa, gravada um tempo/nível por vez (o arquivo pode ser maior que a memória)."""
    nt, nz, ny, nx = f.nt, f.nz, f.lat.size, f.lon.size
    has_t = f.times is not None and not f.fixed
    lat_col = np.repeat(f.lat, nx).round(6)
    lon_col = np.tile(f.lon, ny).round(6)
    columns = (["time"] if has_t else []) + ([f"level_{f.level_units or 'z'}"] if f.has_z else []) \
        + ["lat", "lon", f.name]
    path = base + ".csv"
    with open(path, "w", encoding="utf-8", newline="") as fh:
        if CSV_HEADER:
            L = _grid_header(f, undef, "recorte em CSV")
            L += [f"# linhas de dados: {nt * nz * ny * nx} (uma por tempo{'/nível' if f.has_z else ''}/ponto de grade)",
                  "# colunas: " + ", ".join(columns),
                  "# leitura: pandas.read_csv(arquivo, comment='#')"]
            fh.write("\n".join(L) + "\n")
        first = True
        for it in range(nt):
            for iz in range(nz):
                cols = {}
                if has_t:
                    cols["time"] = np.repeat(f.times[it].isoformat(), ny * nx)
                if f.has_z:
                    cols[columns[1 if has_t else 0]] = np.repeat(f.levels[iz], ny * nx)
                cols["lat"], cols["lon"] = lat_col, lon_col
                cols[f.name] = np.asarray(f.data[it, iz]).ravel()
                pd.DataFrame(cols, columns=columns).to_csv(
                    fh, index=False, header=first, na_rep="" if undef is None else f"{undef:g}",
                    float_format="%.6g")
                first = False
    return [path]


def to_geojson(f: Field, base: str, undef: float | None = None) -> list[str]:
    ny, nx = f.lat.size, f.lon.size
    if ny * nx > 200_000:
        raise ConvertError(f"geojson: {ny*nx:,} pontos é demais para GeoJSON; use tif ou csv")
    labels = [f.time_label(it) + (f"_{f.level_label(iz)}" if f.has_z else "")
              for it in range(f.nt) for iz in range(f.nz)]
    if f.nt * f.nz * ny * nx * 4 > 2 * 2**30:
        raise ConvertError(f"geojson: {f.nt * f.nz} tempos/níveis x {ny*nx:,} pontos é demais para "
                           "GeoJSON; reduza o período ou os níveis, ou use csv")
    flat = np.stack([f.data[it, iz] for it in range(f.nt) for iz in range(f.nz)])
    feats = []
    for j in range(ny):
        for i in range(nx):
            vals = flat[:, j, i]
            props = {"lat": round(float(f.lat[j]), 6), "lon": round(float(f.lon[i]), 6)}
            props.update({k: (None if not np.isfinite(v) else round(float(v), 6))
                          for k, v in zip(labels, vals)})
            feats.append({"type": "Feature",
                          "geometry": {"type": "Point",
                                       "coordinates": [round(float(f.lon[i]), 6), round(float(f.lat[j]), 6)]},
                          "properties": props})
    g = grid_info(f, None)
    g["undef"] = "null (valor ausente)"
    g["propriedades"] = ("cada ponto tem lat, lon e um valor por tempo/nível; a chave é "
                         "AAAAMMDDHH[_nível] (ex.: 2026121500 ou 2026121500_850)")
    g["chaves"] = labels
    fc = {"type": "FeatureCollection", "name": f.name,
          "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
          "bbox": [g["lon_min"], g["lat_min"], g["lon_max"], g["lat_max"]],
          "grid": g,
          "features": feats}
    path = base + ".geojson"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(fc, fh, ensure_ascii=False)
    return [path]


# ------------------------------------------- metadados XML (ISO 19139) ---

def _iso19139(f: Field, it: int, iz: int, grid: np.ndarray, bounds, image: str, fmt_name: str,
              undef: float) -> str:
    """Metadados ISO 19115/19139 de UMA imagem (um tempo, um nível)."""
    from xml.sax.saxutils import escape as e
    import uuid
    a = f.ds.attrs
    g = grid_info(f)
    west, south, east, north = bounds
    ok = grid[np.isfinite(grid) & (grid != undef)]
    vmin, vmax = (float(ok.min()), float(ok.max())) if ok.size else (None, None)
    when = _slice_time(f, it)
    lev = f"{f.levels[iz]:g} {f.level_units}".strip() if f.has_z else ""
    title = f"{f.long_name} ({f.name})" + (f" - {when}" if when != "fixo" else "") + (f" - {lev}" if lev else "")
    realm = str(a.get("realm", "")).lower()
    topic = "oceans" if "ocean" in realm or "seaice" in realm else "climatologyMeteorologyAtmosphere"
    CL = "http://standards.iso.org/iso/19139/resources/gmxCodelists.xml#"
    cs = lambda s: f"<gco:CharacterString>{e(str(s))}</gco:CharacterString>"
    code = lambda el, v: f'<gmd:{el} codeList="{CL}{el}" codeListValue="{v}">{v}</gmd:{el}>'
    abstract = (f"Recorte de {f.long_name} [{f.units or '-'}] do SisMOM (CPTEC/INPE), modelo "
                f"{a.get('source_id', '?')}, experimento {a.get('experiment_id', '?')}, membro "
                f"{a.get('variant_label', '?')}. Tempo: {when}." + (f" Nível: {lev}." if lev else "")
                + f" Arquivo de origem: {g['origem']}. Gerado por sismom_subset.py.")
    contact = a.get("contact")
    party = (f"<gmd:CI_ResponsibleParty><gmd:organisationName>{cs(a.get('institution', 'INPE'))}"
             "</gmd:organisationName>"
             + (f"<gmd:contactInfo><gmd:CI_Contact><gmd:address><gmd:CI_Address><gmd:electronicMailAddress>"
                f"{cs(contact)}</gmd:electronicMailAddress></gmd:CI_Address></gmd:address></gmd:CI_Contact>"
                "</gmd:contactInfo>" if contact else "")
             + f"<gmd:role>{code('CI_RoleCode', 'pointOfContact')}</gmd:role></gmd:CI_ResponsibleParty>")
    dims = ""
    for name, size, res in (("column", grid.shape[1], g["dx"]), ("row", grid.shape[0], g["dy"])):
        dims += (f"<gmd:axisDimensionProperties><gmd:MD_Dimension><gmd:dimensionName>"
                 f"{code('MD_DimensionNameTypeCode', name)}</gmd:dimensionName><gmd:dimensionSize>"
                 f"<gco:Integer>{size}</gco:Integer></gmd:dimensionSize>"
                 + (f'<gmd:resolution><gco:Measure uom="deg">{abs((east-west)/grid.shape[1] if name == "column" else (north-south)/grid.shape[0]):.8g}</gco:Measure></gmd:resolution>'
                    if res is not None else '<gmd:resolution gco:nilReason="inapplicable"/>')
                 + "</gmd:MD_Dimension></gmd:axisDimensionProperties>")
    temporal = ""
    if when != "fixo":
        temporal = (f'<gmd:temporalElement><gmd:EX_TemporalExtent><gmd:extent><gml:TimeInstant gml:id="t{it}">'
                    f"<gml:timePosition>{e(when)}Z</gml:timePosition></gml:TimeInstant></gmd:extent>"
                    "</gmd:EX_TemporalExtent></gmd:temporalElement>")
    vertical = ""
    if f.has_z:
        v = f"{f.levels[iz]:g}"
        vertical = (f"<gmd:verticalElement><gmd:EX_VerticalExtent><gmd:minimumValue><gco:Real>{v}</gco:Real>"
                    f"</gmd:minimumValue><gmd:maximumValue><gco:Real>{v}</gco:Real></gmd:maximumValue>"
                    f'<gmd:verticalCRS gco:nilReason="unknown"/></gmd:EX_VerticalExtent></gmd:verticalElement>')
    band = (f"<gmd:dimension><gmd:MD_Band><gmd:descriptor>{cs(f'{f.long_name} [{f.units or chr(45)}]')}</gmd:descriptor>"
            + (f"<gmd:maxValue><gco:Real>{vmax:.7g}</gco:Real></gmd:maxValue>"
               f"<gmd:minValue><gco:Real>{vmin:.7g}</gco:Real></gmd:minValue>" if vmin is not None else "")
            + "<gmd:bitsPerValue><gco:Integer>32</gco:Integer></gmd:bitsPerValue></gmd:MD_Band></gmd:dimension>")
    created = str(a.get("creation_date", "")) or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = str(a.get("source_url", "")).split()
    online = "".join(
        f"<gmd:onLine><gmd:CI_OnlineResource><gmd:linkage><gmd:URL>{e(u)}</gmd:URL></gmd:linkage>"
        f"<gmd:description>{cs('arquivo de origem no servidor do SisMOM')}</gmd:description>"
        "</gmd:CI_OnlineResource></gmd:onLine>" for u in url)
    lic = a.get("license")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<gmd:MD_Metadata xmlns:gmd="http://www.isotc211.org/2005/gmd" xmlns:gco="http://www.isotc211.org/2005/gco" xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.isotc211.org/2005/gmd http://schemas.opengis.net/iso/19139/20070417/gmd/gmd.xsd">
 <gmd:fileIdentifier>{cs(uuid.uuid5(uuid.NAMESPACE_URL, g['origem'] + image))}</gmd:fileIdentifier>
 <gmd:language><gmd:LanguageCode codeList="http://www.loc.gov/standards/iso639-2/" codeListValue="por">por</gmd:LanguageCode></gmd:language>
 <gmd:characterSet>{code('MD_CharacterSetCode', 'utf8')}</gmd:characterSet>
 <gmd:hierarchyLevel>{code('MD_ScopeCode', 'dataset')}</gmd:hierarchyLevel>
 <gmd:contact>{party}</gmd:contact>
 <gmd:dateStamp><gco:DateTime>{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%S}Z</gco:DateTime></gmd:dateStamp>
 <gmd:metadataStandardName>{cs('ISO 19115:2003/19139')}</gmd:metadataStandardName>
 <gmd:metadataStandardVersion>{cs('1.0')}</gmd:metadataStandardVersion>
 <gmd:spatialRepresentationInfo><gmd:MD_GridSpatialRepresentation>
  <gmd:numberOfDimensions><gco:Integer>2</gco:Integer></gmd:numberOfDimensions>
  {dims}
  <gmd:cellGeometry>{code('MD_CellGeometryCode', 'area')}</gmd:cellGeometry>
  <gmd:transformationParameterAvailability><gco:Boolean>true</gco:Boolean></gmd:transformationParameterAvailability>
 </gmd:MD_GridSpatialRepresentation></gmd:spatialRepresentationInfo>
 <gmd:referenceSystemInfo><gmd:MD_ReferenceSystem><gmd:referenceSystemIdentifier><gmd:RS_Identifier>
  <gmd:code>{cs('EPSG:4326')}</gmd:code><gmd:codeSpace>{cs('EPSG')}</gmd:codeSpace>
 </gmd:RS_Identifier></gmd:referenceSystemIdentifier></gmd:MD_ReferenceSystem></gmd:referenceSystemInfo>
 <gmd:identificationInfo><gmd:MD_DataIdentification>
  <gmd:citation><gmd:CI_Citation>
   <gmd:title>{cs(title)}</gmd:title>
   <gmd:date><gmd:CI_Date><gmd:date><gco:DateTime>{e(created.rstrip('Z'))}</gco:DateTime></gmd:date><gmd:dateType>{code('CI_DateTypeCode', 'creation')}</gmd:dateType></gmd:CI_Date></gmd:date>
   <gmd:identifier><gmd:MD_Identifier><gmd:code>{cs(image)}</gmd:code></gmd:MD_Identifier></gmd:identifier>
  </gmd:CI_Citation></gmd:citation>
  <gmd:abstract>{cs(abstract)}</gmd:abstract>
  <gmd:pointOfContact>{party}</gmd:pointOfContact>
  <gmd:descriptiveKeywords><gmd:MD_Keywords>
   <gmd:keyword>{cs('SisMOM')}</gmd:keyword><gmd:keyword>{cs(f.name)}</gmd:keyword><gmd:keyword>{cs(a.get('source_id', ''))}</gmd:keyword><gmd:keyword>{cs(a.get('table_id', ''))}</gmd:keyword>
  </gmd:MD_Keywords></gmd:descriptiveKeywords>
  {f"<gmd:resourceConstraints><gmd:MD_LegalConstraints><gmd:otherConstraints>{cs(lic)}</gmd:otherConstraints></gmd:MD_LegalConstraints></gmd:resourceConstraints>" if lic else ""}
  <gmd:spatialRepresentationType>{code('MD_SpatialRepresentationTypeCode', 'grid')}</gmd:spatialRepresentationType>
  <gmd:language><gmd:LanguageCode codeList="http://www.loc.gov/standards/iso639-2/" codeListValue="por">por</gmd:LanguageCode></gmd:language>
  <gmd:topicCategory><gmd:MD_TopicCategoryCode>{topic}</gmd:MD_TopicCategoryCode></gmd:topicCategory>
  <gmd:extent><gmd:EX_Extent>
   <gmd:geographicElement><gmd:EX_GeographicBoundingBox>
    <gmd:westBoundLongitude><gco:Decimal>{west:.6f}</gco:Decimal></gmd:westBoundLongitude>
    <gmd:eastBoundLongitude><gco:Decimal>{east:.6f}</gco:Decimal></gmd:eastBoundLongitude>
    <gmd:southBoundLatitude><gco:Decimal>{south:.6f}</gco:Decimal></gmd:southBoundLatitude>
    <gmd:northBoundLatitude><gco:Decimal>{north:.6f}</gco:Decimal></gmd:northBoundLatitude>
   </gmd:EX_GeographicBoundingBox></gmd:geographicElement>
   {temporal}
   {vertical}
  </gmd:EX_Extent></gmd:extent>
 </gmd:MD_DataIdentification></gmd:identificationInfo>
 <gmd:contentInfo><gmd:MD_CoverageDescription>
  <gmd:attributeDescription><gco:RecordType>{e(f.name)}: float32, undef {undef:g}</gco:RecordType></gmd:attributeDescription>
  <gmd:contentType>{code('MD_CoverageContentTypeCode', 'physicalMeasurement')}</gmd:contentType>
  {band}
 </gmd:MD_CoverageDescription></gmd:contentInfo>
 <gmd:distributionInfo><gmd:MD_Distribution>
  <gmd:distributionFormat><gmd:MD_Format><gmd:name>{cs(fmt_name)}</gmd:name><gmd:version gco:nilReason="unknown"/></gmd:MD_Format></gmd:distributionFormat>
  <gmd:transferOptions><gmd:MD_DigitalTransferOptions>{online or '<gmd:offLine gco:nilReason="unknown"/>'}</gmd:MD_DigitalTransferOptions></gmd:transferOptions>
 </gmd:MD_Distribution></gmd:distributionInfo>
 <gmd:dataQualityInfo><gmd:DQ_DataQuality>
  <gmd:scope><gmd:DQ_Scope><gmd:level>{code('MD_ScopeCode', 'dataset')}</gmd:level></gmd:DQ_Scope></gmd:scope>
  <gmd:lineage><gmd:LI_Lineage><gmd:statement>{cs(str(a.get('history', '')).strip() or 'recorte gerado por sismom_subset.py')}</gmd:statement></gmd:LI_Lineage></gmd:lineage>
 </gmd:DQ_DataQuality></gmd:dataQualityInfo>
</gmd:MD_Metadata>
"""


def _bounds(lat, lon, dx, dy):
    return (float(lon[0] - dx / 2), float(lat[0] - dy / 2), float(lon[-1] + dx / 2), float(lat[-1] + dy / 2))


def to_xml(f: Field, base: str, undef: float | None = None) -> list[str]:
    """Metadados ISO 19115/19139: um .xml por tempo e nível, com o mesmo nome das imagens."""
    undef = float(undef if undef is not None else -9999.0)
    out = []
    for it, iz, grid, _, (lat, lon, dx, dy) in _raster_slices(f, "xml", undef):
        sfx = _slice_suffix(f, it, iz)
        path = base + sfx + ".xml"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(_iso19139(f, it, iz, grid, _bounds(lat, lon, dx, dy),
                               os.path.basename(base + sfx), "GeoTIFF / Cloud Optimized GeoTIFF", undef))
        out.append(path)
    return out


# ------------------------------------------------- pacote para WMS ---

def _zdef(f: Field) -> float:
    """Nível padrão das camadas WMS: o mais próximo da superfície."""
    pres = (f.level_units or "").lower() in ("hpa", "pa", "mb", "mbar")
    return float(f.levels.max() if pres else f.levels.min())


RAMP = ["#440154", "#3b528b", "#21918c", "#5ec962", "#fde725"]  # viridis, 5 paradas


def _ramp_stops(vmin: float, vmax: float):
    if not np.isfinite(vmin) or not np.isfinite(vmax):
        vmin, vmax = 0.0, 1.0
    if vmax <= vmin:
        vmax = vmin + 1.0
    return [(vmin + (vmax - vmin) * k / (len(RAMP) - 1), c) for k, c in enumerate(RAMP)]


def to_wms(f: Field, base: str, undef: float | None = None) -> list[str]:
    """Pasta pronta para publicar via WMS, com dimensões TIME e ELEVATION:
    COGs (um por tempo e nível), metadados ISO 19139, mapfile do MapServer com
    índice de tiles, configuração de ImageMosaic + SLD + script REST do GeoServer."""
    undef = float(undef if undef is not None else -9999.0)
    from xml.sax.saxutils import escape as e
    root = base + "_wms"
    img_dir, md_dir = os.path.join(root, "imagens"), os.path.join(root, "metadados")
    os.makedirs(img_dir, exist_ok=True)
    os.makedirs(md_dir, exist_ok=True)
    # nome da camada: fonte_variável_tabela_rodada (o que vem antes da área no nome do recorte)
    stem = re.split(r"_lat-?\d|_lon-?\d", os.path.basename(base))[0]
    layer = re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9_]", "_", stem)).strip("_").lower()[:60] or f.name
    a = f.ds.attrs
    has_t = f.times is not None and not f.fixed
    minutes = has_t and any(t.minute for t in f.times)
    tfmt, tdig = ("%Y%m%d%H%M", 12) if minutes else ("%Y%m%d%H", 10)
    feats, vmin, vmax = [], np.inf, -np.inf
    n = 0
    for it, iz, grid, transform, (lat, lon, dx, dy) in _raster_slices(f, "wms", undef):
        name = f.name + (f"_t{f.times[it]:{tfmt}}" if has_t else "") + (f"_z{f.levels[iz]:g}" if f.has_z else "")
        path = os.path.join(img_dir, name + ".tif")
        _write_geotiff(path, grid, f, it, iz, transform, undef, cog=True)
        bnds = _bounds(lat, lon, dx, dy)
        with open(os.path.join(md_dir, name + ".xml"), "w", encoding="utf-8") as fh:
            fh.write(_iso19139(f, it, iz, grid, bnds, name, "Cloud Optimized GeoTIFF", undef))
        ok = grid[grid != undef]
        if ok.size:
            vmin, vmax = min(vmin, float(ok.min())), max(vmax, float(ok.max()))
        w, s, E, N = bnds
        props = {"location": f"imagens/{name}.tif"}
        if has_t:
            props["time"] = f"{f.times[it]:%Y-%m-%dT%H:%M:%S}Z"
        if f.has_z:
            props["elevation"] = float(f.levels[iz])
        feats.append({"type": "Feature", "properties": props,
                      "geometry": {"type": "Polygon", "coordinates": [[[w, s], [E, s], [E, N], [w, N], [w, s]]]}})
        n += 1
    w, s, E, N = bnds
    stops = _ramp_stops(vmin, vmax)
    title = f"{f.long_name} [{f.units or '-'}] - {a.get('source_id', 'SisMOM')}"
    units_z = f.level_units or "level"

    # ---- índice de tiles (MapServer) ----
    idx = os.path.join(root, f"indice_{layer}.geojson")
    with open(idx, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "features": feats}, fh)

    # ---- extensões das dimensões ----
    if has_t:
        iso = [f"{t:%Y-%m-%dT%H:%M:%S}Z" for t in f.times]
        d = _step_seconds(f.times)
        if f.nt > 2 and np.all(d == d[0]):
            sec = int(d[0])
            period = (f"P{sec // 86400}D" if sec % 86400 == 0 else
                      f"PT{sec // 3600}H" if sec % 3600 == 0 else f"PT{sec // 60}M")
            t_extent = f"{iso[0]}/{iso[-1]}/{period}"
        else:
            t_extent = ",".join(iso)
    z_extent = ",".join(f"{v:g}" for v in f.levels) if f.has_z else ""

    # ---- mapfile do MapServer ----
    md_t = (f'      "wms_timeitem" "time"\n      "wms_timeextent" "{t_extent}"\n'
            f'      "wms_timedefault" "{iso[0]}"\n') if has_t else ""
    md_z = (f'      "wms_dimensionlist" "elevation"\n      "wms_elevation_item" "elevation"\n'
            f'      "wms_elevation_extent" "{z_extent}"\n      "wms_elevation_units" "{units_z}"\n'
            f'      "wms_elevation_default" "{_zdef(f):g}"\n') if f.has_z else ""
    classes = ""
    for (v0, c0), (v1, c1) in zip(stops[:-1], stops[1:]):
        rgb0 = " ".join(str(int(c0[i:i + 2], 16)) for i in (1, 3, 5))
        rgb1 = " ".join(str(int(c1[i:i + 2], 16)) for i in (1, 3, 5))
        classes += (f'    CLASS\n      NAME "{v0:.4g} a {v1:.4g}"\n      EXPRESSION ([pixel] >= {v0:.8g} AND [pixel] <= {v1:.8g})\n'
                    f"      STYLE\n        COLORRANGE {rgb0} {rgb1}\n        DATARANGE {v0:.8g} {v1:.8g}\n"
                    f'        RANGEITEM "pixel"\n      END\n    END\n')
    # uma camada extra por nível (só TIME), para clientes que não enviam ELEVATION (ex.: QGIS)
    per_level = ""
    if f.has_z:
        for v in f.levels:
            lv = f"{v:g}".replace(".", "p").replace("-", "m")
            per_level += f"""  LAYER
    NAME "indice_{layer}_{lv}"
    TYPE POLYGON
    STATUS OFF
    CONNECTIONTYPE OGR
    CONNECTION "indice_{layer}.geojson"
    FILTER ([elevation] = {v:.10g})
    METADATA
      "wms_enable_request" "!*"
    END
    PROJECTION
      "init=epsg:4326"
    END
  END
  LAYER
    NAME "{layer}_{lv}"
    GROUP "{layer}_niveis"
    TYPE RASTER
    STATUS ON
    TILEINDEX "indice_{layer}_{lv}"
    TILEITEM "location"
    PROJECTION
      "init=epsg:4326"
    END
    METADATA
      "wms_title" "{e(title)} - {v:g} {units_z}"
      "wms_group_title" "{e(title)} - por nível"
      "wms_srs" "EPSG:4326 EPSG:3857 EPSG:4674"
      "wms_extent" "{w:.6f} {s:.6f} {E:.6f} {N:.6f}"
{md_t}    END
    PROCESSING "NODATA={undef:g}"
    PROCESSING "RESAMPLE=NEAREST"
{classes}  END
"""
    mapfile = os.path.join(root, f"{layer}.map")
    with open(mapfile, "w", encoding="utf-8") as fh:
        fh.write(f"""# Mapfile do MapServer gerado por sismom_subset.py ({grid_info(f)['origem']})
# Teste:  map2img -m {layer}.map -l {layer} -o teste.png
# WMS:    http://SEU_SERVIDOR/cgi-bin/mapserv?map=/caminho/{layer}.map&SERVICE=WMS&REQUEST=GetCapabilities
MAP
  NAME "sismom_{layer}"
  EXTENT {w:.6f} {s:.6f} {E:.6f} {N:.6f}
  SIZE 800 600
  UNITS DD
  SHAPEPATH "."
  IMAGECOLOR 255 255 255
  PROJECTION
    "init=epsg:4326"
  END
  WEB
    METADATA
      "wms_title" "SisMOM - {e(title)}"
      "wms_abstract" "Recorte gerado por sismom_subset.py a partir de {grid_info(f)['origem']}"
      "wms_onlineresource" "http://localhost/cgi-bin/mapserv?map={layer}.map&"
      "wms_srs" "EPSG:4326 EPSG:3857 EPSG:4674"
      "wms_enable_request" "*"
      "wms_feature_info_mime_type" "text/plain"
    END
  END
  LEGEND
    STATUS OFF
    KEYSIZE 20 12
  END
  LAYER
    NAME "indice_{layer}"
    TYPE POLYGON
    STATUS OFF
    CONNECTIONTYPE OGR
    CONNECTION "indice_{layer}.geojson"
    METADATA
      "wms_enable_request" "!*"
    END
    PROJECTION
      "init=epsg:4326"
    END
  END
  LAYER
    NAME "{layer}"
    TYPE RASTER
    STATUS ON
    TILEINDEX "indice_{layer}"
    TILEITEM "location"
    PROJECTION
      "init=epsg:4326"
    END
    METADATA
      "wms_title" "{e(title)}"
      "wms_srs" "EPSG:4326 EPSG:3857 EPSG:4674"
      "wms_extent" "{w:.6f} {s:.6f} {E:.6f} {N:.6f}"
      "wms_include_items" "all"
{md_t}{md_z}    END
    PROCESSING "NODATA={undef:g}"
    PROCESSING "RESAMPLE=NEAREST"
{classes}  END
{per_level}END
""")

    # ---- GeoServer: ImageMosaic ----
    schema = ["*the_geom:Polygon", "location:String"]
    collectors = []
    gs_files = []
    if has_t:
        schema.append("time:java.sql.Timestamp")
        collectors.append("TimestampFileNameExtractorSPI[timeregex](time)")
        p = os.path.join(img_dir, "timeregex.properties")
        with open(p, "w") as fh:
            fh.write(f"regex=(?<=_t)[0-9]{{{tdig}}},format={'yyyyMMddHHmm' if minutes else 'yyyyMMddHH'}\n")
        gs_files.append(p)
    if f.has_z:
        schema.append("elevation:java.lang.Double")
        collectors.append("DoubleFileNameExtractorSPI[elevationregex](elevation)")
        p = os.path.join(img_dir, "elevationregex.properties")
        with open(p, "w") as fh:
            fh.write("regex=(?<=_z)(-?[0-9]+(?:\\.[0-9]+)?)\n")
        gs_files.append(p)
    p = os.path.join(img_dir, "indexer.properties")
    with open(p, "w") as fh:
        fh.write("# configuração do ImageMosaic do GeoServer (gerada por sismom_subset.py)\n"
                 f"Name={layer}\nTypeName={layer}\nCaching=false\nAbsolutePath=false\n"
                 f"Schema={','.join(schema)}\n"
                 + (f"PropertyCollectors={','.join(collectors)}\n" if collectors else "")
                 + ("TimeAttribute=time\n" if has_t else "")
                 + ("ElevationAttribute=elevation\n" if f.has_z else ""))
    gs_files.append(p)

    sld = os.path.join(root, f"{layer}.sld")
    entries = "\n".join(f'            <ColorMapEntry color="{c}" quantity="{v:.8g}" label="{v:.4g}"/>'
                        for v, c in stops)
    with open(sld, "w", encoding="utf-8") as fh:
        fh.write(f"""<?xml version="1.0" encoding="UTF-8"?>
<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld" xmlns:ogc="http://www.opengis.net/ogc"
  xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xsi:schemaLocation="http://www.opengis.net/sld http://schemas.opengis.net/sld/1.0.0/StyledLayerDescriptor.xsd">
  <NamedLayer>
    <Name>{layer}</Name>
    <UserStyle>
      <Name>sismom_{layer}</Name>
      <Title>{e(title)}</Title>
      <FeatureTypeStyle>
        <Rule>
          <RasterSymbolizer>
            <Opacity>1.0</Opacity>
            <ColorMap type="ramp">
{entries}
            </ColorMap>
          </RasterSymbolizer>
        </Rule>
      </FeatureTypeStyle>
    </UserStyle>
  </NamedLayer>
</StyledLayerDescriptor>
""")

    # nível padrão: o mais próximo da superfície (maior pressão, menor profundidade)
    z_default = "MAXIMUM" if units_z.lower() in ("hpa", "pa", "mb", "mbar") else "MINIMUM"
    dim_xml = ""
    if has_t:
        dim_xml += ("<entry key=\"time\"><dimensionInfo><enabled>true</enabled><presentation>LIST</presentation>"
                    "<units>ISO8601</units><defaultValue><strategy>MINIMUM</strategy></defaultValue>"
                    "</dimensionInfo></entry>")
    if f.has_z:
        dim_xml += (f"<entry key=\"elevation\"><dimensionInfo><enabled>true</enabled><presentation>LIST</presentation>"
                    f"<units>{e(units_z)}</units><unitSymbol>{e(units_z)}</unitSymbol>"
                    f"<defaultValue><strategy>{z_default}</strategy></defaultValue></dimensionInfo></entry>")
    sh = os.path.join(root, "publicar_geoserver.sh")
    with open(sh, "w", encoding="utf-8") as fh:
        fh.write(f"""#!/usr/bin/env bash
# Publica as imagens desta pasta como camada WMS no GeoServer (ImageMosaic com TIME/ELEVATION).
# Gerado por sismom_subset.py.
#
# Uso (no servidor do GeoServer, ou com a pasta "imagens" visível para ele):
#   GEOSERVER=http://localhost:8080/geoserver USUARIO=admin SENHA=geoserver ./publicar_geoserver.sh [pasta_imagens]
# pasta_imagens: caminho da pasta "imagens" como o GeoServer a enxerga (padrão: a desta pasta).
# Recomendado iniciar o GeoServer com -Duser.timezone=GMT.
set -euo pipefail
GS="${{GEOSERVER:-http://localhost:8080/geoserver}}"
AUTH="${{USUARIO:-admin}}:${{SENHA:-geoserver}}"
WS="${{WORKSPACE:-sismom}}"
AQUI="$(cd "$(dirname "$0")" && pwd)"
DIR="${{1:-$AQUI/imagens}}"
CAMADA="{layer}"

echo "workspace $WS"
curl -s -o /dev/null -u "$AUTH" -X POST -H "Content-type: application/json" \\
     -d "{{\\"workspace\\":{{\\"name\\":\\"$WS\\"}}}}" "$GS/rest/workspaces" || true

echo "camada $CAMADA (ImageMosaic em $DIR)"
# índice do mosaico em GeoPackage (o shapefile padrão guarda só a data, sem a hora)
rm -f "$DIR"/sample_image.dat "$DIR/$CAMADA".properties "$DIR"/indice.gpkg*
printf 'SPI=org.geotools.geopkg.GeoPkgDataStoreFactory\ndbtype=geopkg\ndatabase=%s/indice.gpkg\n' "$DIR" > "$DIR/datastore.properties"
curl -sf -u "$AUTH" -X PUT -H "Content-type: text/plain" -d "$DIR" \\
     "$GS/rest/workspaces/$WS/coveragestores/$CAMADA/external.imagemosaic?configure=all"

echo "dimensões"
curl -sf -u "$AUTH" -X PUT -H "Content-type: application/xml" \\
     -d '<coverage><enabled>true</enabled><title>{e(title).replace("'", "")}</title><metadata>{dim_xml}</metadata></coverage>' \\
     "$GS/rest/workspaces/$WS/coveragestores/$CAMADA/coverages/$CAMADA"

echo "estilo"
curl -s -o /dev/null -u "$AUTH" -X DELETE "$GS/rest/workspaces/$WS/styles/sismom_$CAMADA?purge=true" || true
curl -sf -u "$AUTH" -X POST -H "Content-type: application/vnd.ogc.sld+xml" \\
     --data-binary @"$AQUI/$CAMADA.sld" "$GS/rest/workspaces/$WS/styles?name=sismom_$CAMADA"
curl -sf -u "$AUTH" -X PUT -H "Content-type: application/json" \\
     -d "{{\\"layer\\":{{\\"defaultStyle\\":{{\\"name\\":\\"sismom_$CAMADA\\",\\"workspace\\":\\"$WS\\"}}}}}}" \\
     "$GS/rest/layers/$WS:$CAMADA"

echo "pronto: $GS/$WS/wms?SERVICE=WMS&REQUEST=GetCapabilities"
""")
    os.chmod(sh, 0o755)

    ex_t = f"&TIME={iso[0]}" if has_t else ""
    ex_z = f"&ELEVATION={f.levels[0]:g}" if f.has_z else ""
    getmap = (f"SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS={layer}&STYLES=&CRS=EPSG:4326"
              f"&BBOX={s:.4f},{w:.4f},{N:.4f},{E:.4f}&WIDTH=600&HEIGHT=600&FORMAT=image/png{ex_t}{ex_z}")
    readme = os.path.join(root, "LEIAME.txt")
    with open(readme, "w", encoding="utf-8") as fh:
        fh.write(f"""Pacote WMS gerado por sismom_subset.py
Origem: {grid_info(f)['origem']}
Variável: {f.name} - {f.long_name} [{f.units or '-'}]
Imagens: {n} Cloud Optimized GeoTIFF (EPSG:4326), uma por tempo{' e nível' if f.has_z else ''}
Tempos: {('fixo' if not has_t else t_extent)}
{'Níveis (' + units_z + '): ' + z_extent if f.has_z else 'Sem níveis verticais'}
Escala de cores: {stops[0][0]:.4g} a {stops[-1][0]:.4g} (viridis), valor ausente {undef:g} transparente

Conteúdo
  imagens/      COGs ({f.name}_tAAAAMMDDHH{'_zNIVEL' if f.has_z else ''}.tif) + configuração do ImageMosaic do GeoServer
  metadados/    um XML ISO 19115/19139 por imagem
  {layer}.map    mapfile do MapServer (camada "{layer}", índice indice_{layer}.geojson)
  {layer}.sld    estilo SLD para o GeoServer
  publicar_geoserver.sh   publica no GeoServer via REST

MapServer
  Copie a pasta para o servidor e aponte o mapserv para o .map:
    http://SEU_SERVIDOR/cgi-bin/mapserv?map=/caminho/{layer}.map&SERVICE=WMS&REQUEST=GetCapabilities
  GetMap de exemplo:
    ...&{getmap}

GeoServer
  ./publicar_geoserver.sh            (variáveis GEOSERVER, USUARIO, SENHA e WORKSPACE opcionais)
  WMS: http://SEU_GEOSERVER/geoserver/sismom/wms?SERVICE=WMS&REQUEST=GetCapabilities
  GetMap de exemplo:
    ...&{getmap.replace('LAYERS=' + layer, 'LAYERS=sismom:' + layer)}
""")
    return [root + os.sep, readme, mapfile, sh]


# ------------------------------------------------------------- PNG ---
# png:    mapa pronto para ver/apresentar (título, escala de cores, costa, países, estados)
# pnggeo: imagem "crua" georreferenciada (.pgw + .prj) para sobrepor em GIS/WebGIS

CONTOURS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "contornos.json.gz")
_CONTOURS = None


def _contours():
    """Costa, fronteiras e estados do Brasil (Natural Earth 1:50m, domínio público)."""
    global _CONTOURS
    if _CONTOURS is None:
        try:
            import gzip
            with gzip.open(CONTOURS_FILE, "rt", encoding="utf-8") as fh:
                _CONTOURS = json.load(fh)
        except OSError:
            warnings.warn(f"png: {os.path.basename(CONTOURS_FILE)} não encontrado ao lado do script; "
                          "mapas sem linha de costa", stacklevel=3)
            _CONTOURS = {}
    return _CONTOURS


def _mpl():
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        raise ConvertError("PNG requer o pacote matplotlib (pip install matplotlib)")
    return matplotlib, plt


_VAR_STYLE = (  # (teste, colormap, divergente, mínimo zero)
    (lambda n, ln: n in ("pr", "prc", "prsn", "prge", "mrros") or "precip" in ln or "rain" in ln,
     "YlGnBu", False, True),
    (lambda n, ln: n in ("ua", "va", "uas", "vas", "uo", "vo", "wap", "omega") or "wind" in ln
     or "velocity" in ln, "RdBu_r", True, False),
    (lambda n, ln: "temperat" in ln or n in ("ta", "tas", "ts", "tos", "thetao", "tasmax", "tasmin"),
     "RdYlBu_r", False, False),
    (lambda n, ln: n.startswith(("hur", "hus")) or "humid" in ln, "YlGnBu", False, False),
)


def _style(f: Field):
    n, ln = f.name.lower(), f.long_name.lower()
    for test, cmap, div, zero in _VAR_STYLE:
        if test(n, ln):
            return cmap, div, zero
    return "viridis", False, False


def _vrange(f: Field, iz: int, div: bool, zero: bool):
    """Faixa de cores de um nível, igual para todos os tempos (percentis 2-98). Lê um tempo
    por vez e, em recortes grandes, usa uma amostra regular de até ~4 milhões de valores."""
    n2d = f.lat.size * f.lon.size
    step = max(1, (f.nt * n2d) // 4_000_000)
    parts = []
    for it in range(f.nt):
        g = np.asarray(f.data[it, iz]).ravel()[(it * n2d) % step::step]
        parts.append(g[np.isfinite(g)])
    v = np.concatenate(parts) if parts else np.array([], "f4")
    if not v.size:
        return 0.0, 1.0
    lo, hi = (float(x) for x in np.percentile(v, [2, 98]))
    if div:
        m = max(abs(lo), abs(hi)) or 1.0
        return -m, m
    if zero:
        lo = 0.0
    if hi <= lo:
        hi = lo + (abs(lo) * 0.01 or 1.0)
    return lo, hi


def _level_range(f: Field, iz: int, div: bool, zero: bool):
    """Faixa de cores do nível; no recorte em fluxo (por blocos de tempo), a faixa do
    primeiro bloco vale para os seguintes, para as imagens ficarem comparáveis."""
    shared = getattr(f, "color_ranges", None)
    key = (f.name, float(f.levels[iz]) if f.has_z else None)
    if shared is not None and key in shared:
        return shared[key]
    r = _vrange(f, iz, div, zero)
    if shared is not None:
        shared[key] = r
    return r


def _edges(c: np.ndarray) -> np.ndarray:
    if c.size == 1:
        return np.array([c[0] - 0.5, c[0] + 0.5])
    mid = (c[:-1] + c[1:]) / 2
    return np.concatenate([[2 * c[0] - mid[0]], mid, [2 * c[-1] - mid[-1]]])


def _draw_contours(ax, lon_min, lon_max):
    from matplotlib.collections import LineCollection
    styles = {"estados": ("#9a9a9a", 0.4), "paises": ("#444444", 0.6), "costa": ("#111111", 0.7)}
    shifts = [s for s in (-360, 0, 360) if lon_min - 1 < 180 + s and lon_max + 1 > -180 + s]
    for key, (color, lw) in styles.items():
        lines = _contours().get(key, [])
        if not lines:
            continue
        segs = [np.asarray(l, dtype="f4") + np.array([s, 0], "f4") for s in shifts for l in lines]
        ax.add_collection(LineCollection(segs, colors=color, linewidths=lw, zorder=3))


def _title_parts(f: Field, it: int, iz: int):
    a = f.ds.attrs
    when = (f"{f.times[it]:%d/%m/%Y %H:%M} UTC" if f.times is not None and not f.fixed else "campo fixo")
    lev = f"nível {f.levels[iz]:g} {f.level_units}".strip() if f.has_z else ""
    model = " ".join(str(a.get(k, "")) for k in ("source_id", "experiment_id") if a.get(k))
    run = str(a.get("variant_label", ""))
    return when, lev, model, run


def _lon_label(x, _=None) -> str:
    x = (x + 180) % 360 - 180  # 200 -> -160 (caixas que cruzam a linha de data)
    x = round(x, 6) + 0.0
    return f"{abs(x):g}°{'W' if x < 0 else 'E' if 0 < x < 180 else ''}"


PALETAS_OPERACIONAIS = True  # --paleta auto desliga: escala automática (percentis)
# --interpolar: PNG em contornos preenchidos (interpolação linear entre os pontos de grade)
# em vez de uma caixa por ponto
PNG_INTERPOLADO = False
N_FAIXAS_AUTO = 20  # faixas de cor da escala automática no PNG interpolado


def _escala(f: Field):
    """Escala das figuras operacionais do SisMOM para o campo, se houver (paletas.py)."""
    return paletas.escolher(f) if PALETAS_OPERACIONAIS else None


def _ticks(e) -> list:
    """Rótulos da barra: todos os níveis, ou um sim, um não quando são muitos."""
    n = list(e.niveis)
    inteiros = [x for x in n if float(x).is_integer()]
    if len(n) > 16 and len(inteiros) < len(n) and len(inteiros) >= 6:
        return inteiros  # escala de meio em meio (ex.: salinidade): só os inteiros, como nas figuras
    if len(n) > 26 or sum(len(f"{x:g}") + 1 for x in n) > 60:
        return n[::2]  # muitos rótulos ou compridos (ex.: 980 a 1036 hPa): um sim, um não
    return n


def _tick_size(e) -> float:
    """Fonte dos rótulos da barra: menor quando são muitos ou compridos (ex.: 980 a 1036 hPa)."""
    chars = sum(len(f"{x:g}") + 1 for x in _ticks(e))
    return 8 if chars <= 60 else 7 if chars <= 75 else 6


def to_png(f: Field, base: str, undef: float | None = None) -> list[str]:
    """Um mapa PNG por tempo e nível, com título, escala de cores e contornos."""
    _, plt = _mpl()
    if f.lat.size < 2 or f.lon.size < 2:
        raise ConvertError("png: o recorte tem um ponto só; use csv ou txt (ou uma área com --bbox)")
    cmap, div, zero = _style(f)
    esc = _escala(f)
    if esc is not None:
        cmap, norm = paletas.cmap_norm(esc)
    lon_e, lat_e = _edges(f.lon), _edges(f.lat)
    interp = PNG_INTERPOLADO
    if interp:  # contornos vão de centro a centro: o mapa termina no último ponto de grade
        lon0, lon1, lat0, lat1 = f.lon.min(), f.lon.max(), f.lat.min(), f.lat.max()
    else:
        lon0, lon1, lat0, lat1 = lon_e.min(), lon_e.max(), lat_e.min(), lat_e.max()
    aspect = 1 / max(np.cos(np.deg2rad((lat0 + lat1) / 2)), 0.2)
    w_in = 8.0
    h_map = w_in * 0.78 * (lat1 - lat0) * aspect / max(lon1 - lon0, 1e-6)
    h_in = float(np.clip(h_map + 1.9, 4.0, 11.0))
    units = f" [{f.units}]" if f.units else ""
    if esc is not None:
        units = f" [{esc.unidade}]"
    out = []
    for iz in range(f.nz):
        if esc is None:
            vmin, vmax = _level_range(f, iz, div, zero)
            cores = dict(cmap=cmap, vmin=vmin, vmax=vmax)
            from matplotlib.ticker import MaxNLocator
            faixas = MaxNLocator(N_FAIXAS_AUTO).tick_values(vmin, vmax)  # valores redondos
            faixas = faixas[(faixas >= vmin) & (faixas <= vmax)]
            faixas = faixas if faixas.size >= 3 else np.linspace(vmin, vmax, N_FAIXAS_AUTO + 1)
        else:
            cores = dict(cmap=cmap, norm=norm)
            faixas = list(esc.niveis)
        for it in range(f.nt):
            when, lev, model, run = _title_parts(f, it, iz)
            fig, ax = plt.subplots(figsize=(w_in, h_in), dpi=120)
            dado = f.data[it, iz] if esc is None else esc.converter(f.data[it, iz])
            grid = np.ma.masked_invalid(dado)
            if interp:
                m = ax.contourf(f.lon, f.lat, grid, levels=faixas, zorder=1,
                                extend="both" if esc is not None or not zero else "max", **cores)
                m.set_rasterized(True)
            else:
                m = ax.pcolormesh(lon_e, lat_e, grid, shading="flat", zorder=1, rasterized=True, **cores)
            _draw_contours(ax, lon0, lon1)
            ax.set_xlim(lon0, lon1)
            ax.set_ylim(lat0, lat1)
            ax.set_aspect(aspect)
            # valor ausente (ex.: terra numa variável de oceano)
            ax.set_facecolor("#e6e6e6" if esc is None else esc.fundo)
            ax.xaxis.set_major_formatter(_lon_label)
            ax.yaxis.set_major_formatter(lambda y, _: f"{abs(y):g}°{'S' if y < 0 else 'N' if y > 0 else ''}")
            ax.tick_params(labelsize=8)
            ax.grid(color="white", lw=0.4, alpha=0.6, zorder=2)
            ax.set_title(f"{f.long_name}{units}", fontsize=11, loc="left", pad=18)
            ax.text(0, 1.012, "   ".join(x for x in (when, lev) if x), transform=ax.transAxes,
                    fontsize=9, va="bottom")
            ax.text(1, 1.012, model, transform=ax.transAxes, fontsize=8, ha="right", va="bottom",
                    color="#555555")
            if esc is None:
                cb = fig.colorbar(m, ax=ax, orientation="horizontal", fraction=0.045, pad=0.07,
                                  extend="max" if zero else "both")
            else:
                cb = fig.colorbar(m, ax=ax, orientation="horizontal", fraction=0.045, pad=0.07,
                                  extend="both", ticks=_ticks(esc), spacing="uniform", drawedges=True)
                cb.ax.set_xticklabels([f"{x:g}" for x in _ticks(esc)])
            cb.set_label(f"{f.name}{units}", fontsize=8)
            cb.ax.tick_params(labelsize=8 if esc is None else _tick_size(esc))
            fig.text(0.01, 0.005, f"SisMOM/CPTEC-INPE  {run}  {grid_info(f)['origem']}",
                     fontsize=6, color="#777777", va="bottom")
            path = base + _slice_suffix(f, it, iz) + ".png"
            fig.savefig(path, bbox_inches="tight", dpi=120)
            plt.close(fig)
            out.append(path)
    return out


def to_pnggeo(f: Field, base: str, undef: float | None = None) -> list[str]:
    """PNG georreferenciado (RGBA, um pixel por ponto de grade, ausente transparente)
    + world file .pgw + .prj, um por tempo e nível, e uma legenda por nível."""
    matplotlib, plt = _mpl()
    get, lat, lon, dx, dy = _regular_grid(f, "pnggeo")
    cmap_name, div, zero = _style(f)
    cmap = matplotlib.colormaps[cmap_name]
    units = f" [{f.units}]" if f.units else ""
    esc = _escala(f)
    if esc is not None:
        cmap, norm_esc = paletas.cmap_norm(esc)
        units = f" [{esc.unidade}]"
    out = []
    for iz in range(f.nz):
        if esc is None:
            vmin, vmax = _level_range(f, iz, div, zero)
            norm = matplotlib.colors.Normalize(vmin, vmax, clip=True)
        else:
            norm = norm_esc
        lev_sfx = f"_{f.level_label(iz)}" if f.has_z else ""
        # legenda (escala de cores) do nível
        fig = plt.figure(figsize=(4.2, 0.9), dpi=120)
        cax = fig.add_axes([0.05, 0.55, 0.9, 0.25])
        cb = matplotlib.colorbar.ColorbarBase(
            cax, cmap=cmap, norm=norm, orientation="horizontal",
            extend="both" if esc is not None else "max" if zero else "both",
            **({} if esc is None else dict(ticks=_ticks(esc), spacing="uniform", drawedges=True)))
        cb.set_label(f"{f.name}{units}" + (f"  {f.levels[iz]:g} {f.level_units}" if f.has_z else ""),
                     fontsize=8)
        cb.ax.tick_params(labelsize=7)
        leg = f"{base}{lev_sfx}_legenda.png"
        fig.savefig(leg, dpi=120, transparent=True)
        plt.close(fig)
        out.append(leg)
        for it in range(f.nt):
            grid = get(it, iz)[::-1]  # norte em cima
            if esc is not None:
                grid = esc.converter(grid)
            rgba = (cmap(norm(np.nan_to_num(grid))) * 255).astype("uint8")
            rgba[..., 3] = np.where(np.isfinite(grid), 255, 0)
            path = base + _slice_suffix(f, it, iz) + "_geo.png"
            plt.imsave(path, rgba)
            with open(path[:-4] + ".pgw", "w") as fh:  # centro do pixel superior esquerdo
                fh.write(f"{dx:.10f}\n0\n0\n{-dy:.10f}\n{lon[0]:.10f}\n{lat[-1]:.10f}\n")
            with open(path[:-4] + ".prj", "w") as fh:
                fh.write(WGS84_WKT)
            with open(path + ".aux.xml", "w") as fh:  # o GDAL/QGIS lê o CRS daqui
                fh.write(f"<PAMDataset><SRS>{WGS84_WKT}</SRS></PAMDataset>\n")
            out += [path, path[:-4] + ".pgw", path[:-4] + ".prj", path + ".aux.xml"]
    return out


WRITERS = {"grads": to_grads, "bin": to_bin, "tif": to_tif, "cog": to_cog, "asc": to_asc,
           "txt": to_txt, "csv": to_csv, "geojson": to_geojson, "xml": to_xml, "wms": to_wms,
           "png": to_png, "pnggeo": to_pnggeo}


def convert(nc_path: str, formats, out_dir: str | None = None, var: str | None = None,
            undef: float | None = None, base_name: str | None = None,
            color_ranges: dict | None = None) -> list[str]:
    """Converte um NetCDF para os formatos pedidos. Devolve os arquivos gerados.
    base_name troca o nome-base dos arquivos; color_ranges (dict) fixa a escala de cores
    dos PNG entre chamadas (usado no recorte em fluxo)."""
    formats = [x.lower() for x in formats]
    bad = [x for x in formats if x not in FORMATS]
    if bad:
        raise ConvertError(f"formato(s) desconhecido(s): {', '.join(bad)}. Opções: {', '.join(FORMATS)}")
    out_dir = out_dir or os.path.dirname(os.path.abspath(nc_path))
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.join(out_dir, base_name or os.path.splitext(os.path.basename(nc_path))[0])
    f = Field(nc_path, var)
    f.color_ranges = color_ranges
    out = []
    try:
        for fmt in formats:
            if fmt == "nc":
                continue
            out += WRITERS[fmt](f, base, undef)
    finally:
        f.ds.close()
    return out


# ------------------------------------------------------------- CLI ---

def parse_time(v):
    if v is None or str(v).strip() == "":
        return None
    v = str(v).strip()
    try:
        if v.isdigit() and len(v) in (8, 10):
            return pd.Timestamp(datetime.strptime(v, "%Y%m%d%H" if len(v) == 10 else "%Y%m%d"))
        ts = pd.Timestamp(v)
        return ts.tz_convert("UTC").tz_localize(None) if ts.tzinfo else ts
    except ValueError:
        raise SubsetError(f"data inválida: {v!r} (use 2026-12-15T06, 2026121506 ou 2026-12-15)")


_HEADERS: dict = {}


def _levels_of(url: str, size: str = "") -> dict:
    """Cabeçalho da variável principal: nome longo, unidade e dimensão vertical.
    Fica em cache na memória e em disco (chave: endereço + tamanho na listagem)."""
    if url not in _HEADERS:
        if em_disco(url):
            try:
                size = _validator(url)  # no disco: data + tamanho exatos
            except OSError:
                size = ""
        key = f"{url}|{size}"
        hit = cache_get("cabecalho", key) if size else None
        if hit is not None:
            _HEADERS[url] = hit["info"]
        else:
            info = _read_header(url)
            _HEADERS[url] = info
            if size and "error" not in info:
                cache_put("cabecalho", key, {"info": info})
    return _HEADERS[url]


def headers(files, workers: int = 8) -> list[dict]:
    """Cabeçalhos de vários arquivos em paralelo (só lê o início de cada um)."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(lambda f: _levels_of(usable_url(f), f.size), files))


def _read_header(url: str) -> dict:
    try:
        return retry(_read_header1, url)
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


def _read_header1(url: str) -> dict:
    with h5_lock(), _open_remote(url, 2**18, "readahead") as f:
        if True:
            if f.read(4) != b"\x89HDF":
                return {"error": "não é NetCDF4/HDF5"}
            f.seek(0)
            with h5py.File(f, "r") as h:
                main = max((v for v in h.values() if isinstance(v, h5py.Dataset)),
                           key=lambda v: v.ndim * 10**12 + v.size)
                dims = [dl[0].name.lstrip("/") if len(dl) else "" for dl in main.dims]
                cattrs = {d: _clean_attrs(h[d].attrs) for d in dims if d in h}
                va = _clean_attrs(main.attrs)
                base = {"var": main.name.lstrip("/"),
                        "var_long_name": str(va.get("long_name") or va.get("standard_name") or ""),
                        "var_units": str(va.get("units") or "")}
                z = _detect_axes(dims, cattrs).get("Z")
                if not z or z not in h:
                    return {**base, "dim": None}
                a = cattrs[z]
                return {**base, "dim": z, "units": a.get("units", ""),
                        "long_name": a.get("long_name") or a.get("standard_name", ""),
                        "values": [float(x) for x in h[z][()]]}


def _long(info: dict) -> str:
    if "error" in info:
        return f"(erro ao ler: {info['error']})"
    ln = info.get("var_long_name", "")
    u = info.get("var_units", "")
    return f"{ln} [{u}]" if u else ln


def print_vars(files, long_names: bool, grouped: bool = False, indent: str = ""):
    """Lista as variáveis; com long_names, lê o cabeçalho de cada arquivo."""
    if not long_names:
        for f in files:
            print(f"{indent}{f.variable + ':' + f.table:24s} {f.size:>6s}  {f.filename}")
        return
    print(f"{indent}(lendo os nomes longos de {len(files)} arquivos...)", file=sys.stderr, flush=True)
    infos = headers(files)
    if not grouped:
        for f, info in zip(files, infos):
            print(f"{indent}{f.variable + ':' + f.table:24s} {f.size:>6s}  {_long(info)}")
        return
    by_var: dict = {}
    for f, info in zip(files, infos):
        by_var.setdefault(f.variable, ([], info))[0].append(f.table)
    w = max(len(v) for v in by_var) + 2
    tw = max(len(", ".join(t)) for t, _ in by_var.values()) + 2
    for v, (tabs, info) in sorted(by_var.items()):
        print(f"{indent}{v:{w}s}{', '.join(tabs):{tw}s}{_long(info)}")


def list_levels(source: Source, run: str, workers: int = 8, show_all: bool = False):
    files = source.files(run)
    if not files:
        raise SubsetError(f"rodada {run} sem arquivos em {source.run_url(run)}")
    infos = headers(files, workers)
    print(f"# níveis verticais — fonte {source.name}, rodada {run}")
    groups = {}
    for f, info in zip(files, infos):
        key = f"{f.variable}:{f.table}"
        if "error" in info:
            print(f"{key:24s} erro: {info['error']}")
        elif info.get("dim"):
            sig = (info["dim"], info["units"], tuple(info["values"]))
            groups.setdefault(sig, []).append(key)
        elif show_all:
            print(f"{key:24s} sem dimensão vertical")
    for (dim, units, vals), keys in groups.items():
        print(f"\n{dim} ({units}), {len(vals)} níveis:")
        print("  " + " ".join(f"{v:g}" for v in vals))
        print("  variáveis: " + ", ".join(keys))
    if not groups:
        print("nenhuma variável com dimensão vertical")


def print_info(meta: VarMeta, fe: FileEntry):
    units = f" [{meta.attrs['units']}]" if meta.attrs.get("units") else ""
    print(f"{fe.variable}:{fe.table}  {meta.attrs.get('long_name', '')}{units}  ({fe.filename})")
    print("  dims:", dict(zip(meta.dims, meta.shape)), " chunks:", meta.chunks)
    for ax, lab in (("Y", "lat"), ("X", "lon")):
        d = meta.axes.get(ax)
        if d in meta.coords:
            print(f"  {lab} ({d}): {meta.coords[d].min():.3f} a {meta.coords[d].max():.3f}")
    if meta.times is not None:
        print(f"  tempo: {meta.times[0]} a {meta.times[-1]} ({len(meta.times)} passos)")
    z = meta.axes.get("Z")
    if z in meta.coords:
        u = meta.coord_attrs[z].get("units", "")
        print(f"  níveis ({z}, {u}):", " ".join(f"{x:g}" for x in meta.coords[z]))


# bytes em disco por byte do recorte descomprimido (float32), por formato; estimativa
# conservadora, para avisar antes de baixar quando o resultado não cabe no disco
_DISK_FACTOR = {"grads": 1.0, "bin": 1.0, "tif": 0.8, "cog": 1.0, "asc": 2.5, "txt": 2.5,
                "csv": 12.0, "geojson": 6.0, "xml": 0.0, "wms": 1.0, "png": 0.05, "pnggeo": 0.3}


def estimate_disk(remote: int, raw: int, formats, streaming: bool = False) -> int:
    """Espaço em disco do resultado: o NetCDF (mesmo intermediário) ocupa uns o mesmo que
    o lido do servidor (em fluxo, só uns dois blocos de cada vez); os demais formatos, uma
    fração do tamanho descomprimido."""
    nc = remote * 1.1
    if streaming and raw:
        nc = min(nc, nc * 2 * STREAM_BLOCK_BYTES / raw)
    return int(nc + sum(_DISK_FACTOR.get(x, 1.0) * raw for x in formats if x != "nc"))


def _disk_free(path: str) -> int | None:
    import shutil
    p = os.path.abspath(path or ".")
    while p and not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def _all_missing(path: str, name: str) -> bool:
    """True se a variável só tem valores ausentes; lê uma fatia do primeiro eixo por vez e
    para na primeira com algum valor (não carrega o recorte inteiro na memória)."""
    import netCDF4
    with HDF_LOCK, netCDF4.Dataset(path) as chk:
        v = chk[name]
        n = v.shape[0] if v.ndim else 1
        for i in range(n):
            vv = v[i] if v.ndim else v[...]
            if not (np.ma.isMaskedArray(vv) and vv.mask.all()):
                return False
    return True


# formatos gerados uma imagem por tempo/nível: podem ser convertidos enquanto o resto baixa
STREAM_FORMATS = {"tif", "cog", "png", "pnggeo", "asc", "xml"}
STREAM_MIN_BYTES = 256 * 2**20     # recortes menores que isso são baixados e convertidos de uma vez
STREAM_BLOCK_BYTES = 512 * 2**20   # tamanho (descomprimido) de cada bloco de tempos


def _time_blocks(parts, nt_block: int):
    """Divide parts (lista de [meta, sel, lon]) em blocos de até nt_block tempos,
    mantendo a ordem; um bloco pode juntar o fim de um arquivo e o começo do seguinte."""
    flat = []
    for k, (m, sel, _) in enumerate(parts):
        tpos = m.dims.index(m.axes["T"])
        flat += [(k, i) for i in sel[tpos]]
    for b in range(0, len(flat), nt_block):
        block, cur = [], None
        for k, i in flat[b:b + nt_block]:
            if cur is None or cur[0] != k:
                cur = (k, [])
                block.append(cur)
            cur[1].append(i)
        out = []
        for k, idx in block:
            m, sel, lon = parts[k]
            tpos = m.dims.index(m.axes["T"])
            s2 = list(sel)
            s2[tpos] = np.asarray(idx)
            out.append((m, s2, lon))
        yield out


def _convert_into(path, formats, out_dir, organized: bool, **kw) -> list[str]:
    """convert() gravando cada formato na sua subpasta (out_dir/cog, out_dir/png...) quando
    organized, ou tudo em out_dir."""
    if not organized:
        return convert(path, formats, out_dir, **kw)
    out = []
    for fmt in formats:
        out += convert(path, [fmt], os.path.join(out_dir, fmt), **kw)
    return out


def _stream_convert(parts, meta0, formats, out_dir, tmpdir, name, a, source, run, log,
                    raw: int, nt_total: int, organized: bool = False):
    """Recorte em fluxo: baixa um bloco de tempos para um NetCDF temporário e, enquanto o
    bloco seguinte é baixado, converte o anterior (tif/cog/png...) numa outra thread e o
    apaga. A memória e o disco temporário ficam limitados a uns dois blocos."""
    from concurrent.futures import ThreadPoolExecutor

    per_time = max(1, raw // max(1, nt_total))
    nt_block = int(max(1, min(nt_total, STREAM_BLOCK_BYTES // per_time)))
    blocks = list(_time_blocks([list(p) for p in parts], nt_block))
    log(f"  em fluxo: {len(blocks)} bloco(s) de até {nt_block} tempo(s); cada bloco é convertido "
        "enquanto o seguinte é baixado")
    ranges, made = {}, []
    quiet = a.quiet or getattr(a, "parallel", False)
    prev_h5 = _H5["lock"]
    _H5["lock"] = True  # leitura (h5py/xarray) e gravação (netCDF4) em threads diferentes

    def conv(path):
        try:
            with warnings.catch_warnings(record=True) as ws:
                warnings.simplefilter("always")
                res = _convert_into(path, formats, out_dir, organized, undef=a.undef,
                                    base_name=name, color_ranges=ranges)
            for w in {str(w.message) for w in ws}:
                log(f"  aviso: {w}")
            return res
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    try:
        with ThreadPoolExecutor(1) as ex:
            pending = None
            for k, block in enumerate(blocks, 1):
                path = os.path.join(tmpdir, f"bloco{k:04d}.nc")
                write_subset(block, path, concurrency=a.concurrency, mem_budget=a.mem_budget,
                             complevel=1, quiet=quiet,
                             note=f"(fonte {source.name}, rodada {run}, bloco {k})")
                if pending is not None:
                    made += pending.result()  # no máximo um bloco esperando conversão
                log(f"  bloco {k}/{len(blocks)} lido; convertendo")
                pending = ex.submit(conv, path)
            if pending is not None:
                made += pending.result()
    except ConvertError as e:
        raise SubsetError(f"conversão: {e}")
    finally:
        _H5["lock"] = prev_h5
    return list(dict.fromkeys(made))


def _acum_cfg(source, var, a) -> dict:
    """Convenção dos valores para o acumulado: --acum-unidade/--acum-tipo, senão a da fonte."""
    cfg = dict(source.acumulacao.get(var) or {}) if source is not None else {}
    if getattr(a, "acum_unidade", None):
        cfg = {"unidade": a.acum_unidade}
    if getattr(a, "acum_tipo", None):
        cfg["tipo"] = a.acum_tipo
    if getattr(a, "acum_zera", None):
        cfg["zera"] = a.acum_zera
    return cfg


def run_one(source, run, spec, a, q, log, out_dir_or_file, single_file):
    files = pick_files(source, run, spec, a.table, q.start, q.end)
    var = files[0].variable
    log(f"[{source.name}/{var}:{files[0].table}] {len(files)} arquivo(s); lendo metadados")
    parts = []
    for fe in files:
        meta = load_meta(usable_url(fe, log), var)
        if a.info:
            print_info(meta, fe)
            continue
        try:
            sel, new_lon = build_selection(meta, q)
        except SubsetError:
            if len(files) > 1 and meta.times is not None:
                continue
            raise
        tpos = meta.dims.index(meta.axes["T"]) if "T" in meta.axes else None
        if tpos is not None and len(sel[tpos]) == 0:
            continue
        parts.append([meta, sel, new_lon])
    if a.info:
        return None
    if not parts:
        t = [f.period for f in files]
        raise SubsetError(f"nenhum tempo no intervalo pedido (arquivos cobrem {', '.join(map(str, t))})")
    # passo de tempo aplicado sobre a série concatenada
    if q.step > 1 and "T" in parts[0][0].axes:
        k = 0
        for p in parts:
            tpos = p[0].dims.index(p[0].axes["T"])
            idx = p[1][tpos]
            keep = [(k + i) % q.step == 0 for i in range(len(idx))]
            k += len(idx)
            p[1][tpos] = idx[np.array(keep, bool)]
        parts = [p for p in parts if len(p[1][p[0].dims.index(p[0].axes["T"])])]
    meta0, sel0 = parts[0][0], parts[0][1]
    total = sum(remote_bytes(m, s) for m, s, _ in parts)
    shape = dict(zip(meta0.dims, map(len, sel0)))
    if "T" in meta0.axes:
        shape[meta0.axes["T"]] = sum(len(s[m.dims.index(m.axes["T"])]) for m, s, _ in parts)
    raw = int(np.prod(list(shape.values()))) * meta0.dtype.itemsize  # recorte descomprimido
    origem = "do disco" if all(em_disco(m.url) for m, _, _ in parts) else "do servidor"
    log(f"  recorte {shape}: {total/1e6:,.0f} MB a ler {origem} "
        f"({raw/1e6:,.0f} MB descomprimido)")
    formats_req = list(dict.fromkeys(x.lower() for x in (a.format or ["nc"])))
    nt_req = shape.get(meta0.axes.get("T"), 1) if "T" in meta0.axes else 1
    acum = getattr(a, "acumular", None)
    streaming = ("nc" not in formats_req and set(formats_req) <= STREAM_FORMATS and nt_req > 1
                 and raw > STREAM_MIN_BYTES and not getattr(a, "no_stream", False) and not acum)
    disk_need = estimate_disk(total, raw, formats_req, streaming)
    if a.dry_run:
        log(f"  espaço em disco estimado para {', '.join(formats_req)}: {disk_need/1e9:,.1f} GB")
        return None
    if a.max_gb and total > a.max_gb * 1e9:
        raise SubsetError(f"precisaria ler {total/1e9:.1f} GB {origem} (limite {a.max_gb} GB, "
                          "medido no que é lido, comprimido). "
                          "Reduza --start/--end, use --step/--levels ou aumente --max-gb.")
    check_dir = os.path.dirname(os.path.abspath(out_dir_or_file)) if single_file else out_dir_or_file
    free = _disk_free(check_dir)
    if free is not None and disk_need > free:
        raise SubsetError(f"o resultado precisa de uns {disk_need/1e9:,.1f} GB em disco "
                          f"({', '.join(formats_req)}), mas há só {free/1e9:,.1f} GB livres em "
                          f"{os.path.abspath(check_dir)}. Reduza o pedido ou use outra pasta com -o.")
    if single_file:
        stem = os.path.splitext(out_dir_or_file)[0]  # -o tas_sp.tif -> base tas_sp
        out_dir = os.path.dirname(os.path.abspath(out_dir_or_file))
        os.makedirs(out_dir, exist_ok=True)
        name = os.path.basename(stem)
    else:
        # organização padrão: <saída>/<rodada>/<formato>/ (--flat grava tudo direto na saída)
        out_dir = out_dir_or_file if getattr(a, "flat", False) else os.path.join(out_dir_or_file, run)
        name = f"{source.name}_{var}_{files[0].table}_{run}"
        if q.lat_min is not None or q.lon_min is not None:
            fmt = lambda x: "" if x is None else f"{x:g}"
            name += f"_lat{fmt(q.lat_min)}_{fmt(q.lat_max)}_lon{fmt(q.lon_min)}_{fmt(q.lon_max)}"
        if meta0.times is not None and "T" in meta0.axes and len(meta0.times) > 1:
            t0 = meta0.times[sel0[meta0.dims.index(meta0.axes['T'])][0]]
            ml, sl = parts[-1][0], parts[-1][1]
            t1 = ml.times[sl[ml.dims.index(ml.axes['T'])][-1]]
            name += f"_{t0:%Y%m%d%H}-{t1:%Y%m%d%H}"

    formats = list(dict.fromkeys(x.lower() for x in (a.format or ["nc"])))
    extra = [x for x in formats if x != "nc"]
    keep_nc = "nc" in formats
    if acum:
        from .acumulado import duracao, rotulo
        # o passo não entra no nome: cada imagem já leva o fim da sua janela (a validade)
        name_acc = name if single_file else name + f"_acum{rotulo(duracao(acum))}"
    # sem "nc" pedido, o NetCDF é só intermediário: vai para uma pasta temporária
    import tempfile
    organized = not single_file and not getattr(a, "flat", False)
    os.makedirs(out_dir, exist_ok=True)
    nc_dir = os.path.join(out_dir, "nc") if organized else out_dir
    if keep_nc:
        os.makedirs(nc_dir, exist_ok=True)
    tmpdir = None if keep_nc and not acum else tempfile.mkdtemp(prefix="sismom_", dir=out_dir)
    out = os.path.join(tmpdir if acum or not keep_nc else nc_dir, name + ".nc")
    t = time.time()
    nt_total = shape.get(meta0.axes.get("T"), 1) if "T" in meta0.axes else 1
    if streaming:
        try:
            made = _stream_convert(parts, meta0, extra, out_dir, tmpdir, name, a, source, run,
                                   log, raw, nt_total, organized)
        finally:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)
        log(f"  {len(made)} arquivo(s) em {out_dir} ({time.time()-t:.0f} s)")
        for r in made:
            print(r)
        return made
    try:
        write_subset([tuple(p) for p in parts], out, concurrency=a.concurrency,
                     mem_budget=a.mem_budget,
                     complevel=a.complevel, quiet=a.quiet or getattr(a, "parallel", False),
                     note=f"(fonte {source.name}, rodada {run})")
        try:  # aviso útil: ponto/área só com valores ausentes (ex.: ponto em terra no oceano)
            if _all_missing(out, meta0.name):
                log("  aviso: todos os valores do recorte são ausentes "
                    "(ex.: ponto em terra numa variável de oceano); tente um ponto próximo")
        except Exception:  # noqa: BLE001
            pass
        if acum:
            from .acumulado import AcumuloError, acumular
            dst = os.path.join(nc_dir if keep_nc else tmpdir, name_acc + ".nc")
            try:
                ini = (parse_time(getattr(a, "acum_inicio", None)) or parse_time(getattr(a, "start", None))
                       or pd.Timestamp(datetime.strptime(run, "%Y%m%d%H")))  # padrão: a condição inicial
                r = acumular(out, dst, acum, inicio=ini,
                             passo=getattr(a, "acum_passo", None), fim=q.end, complevel=a.complevel,
                             cfg=_acum_cfg(source, var, a), var=meta0.name, log=log)
            except AcumuloError as e:
                raise SubsetError(f"acumulado: {e}")
            os.remove(out)
            out = dst
            log(f"  acumulado em {r['duracao']} a cada {r['passo']} desde {r['inicio']:%Y-%m-%d %H:%M}: "
                f"{r['janelas']} janela(s), em {r['unidade']} (valores do arquivo: {r['tipo']})")
        if keep_nc:
            log(f"  salvo em {out} ({os.path.getsize(out)/1e6:.2f} MB, {time.time()-t:.0f} s)")
        else:
            log(f"  recorte lido ({time.time()-t:.0f} s); convertendo para {', '.join(extra)}")
        made = []
        if extra:
            try:
                with warnings.catch_warnings(record=True) as ws:
                    warnings.simplefilter("always")
                    made = _convert_into(out, extra, out_dir, organized, undef=a.undef)
                for w in ws:
                    log(f"  aviso: {w.message}")
            except ConvertError as e:
                raise SubsetError(f"conversão: {e}")
            for m in made:
                log(f"  salvo em {m}")
    finally:
        if tmpdir:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)
    results = ([out] if keep_nc else []) + made
    for r in results:
        print(r)
    return results


def _ask(prompt, default=None):
    s = input(f"{prompt}" + (f" [{default}]" if default not in (None, "") else "") + ": ").strip()
    return s or (default if default is not None else "")


def interactive(sources, a):
    names = list(sources)
    print("\nFontes cadastradas:")
    for i, n in enumerate(names, 1):
        print(f"  {i}) {n:14s} {sources[n].description}")
    s = _ask("Escolha a fonte (número ou nome)", "1")
    src = sources[names[int(s) - 1]] if s.isdigit() else sources[s]
    runs = src.runs()
    print("Rodadas mais recentes:", " ".join(runs[-8:]))
    a.run = _ask("Rodada (AAAAMMDDHH, AAAA-MM-DD ou latest)", "latest")
    run = parse_run(a.run, src)
    files = src.files(run)
    print(f"\nVariáveis de {src.name}/{run}:")
    if a.short_names:
        pairs = sorted({(f.variable, f.table) for f in files})
        line = ""
        for v, t in pairs:
            line += f"{v + ':' + t:22s}"
            if len(line) > 88:
                print("  " + line)
                line = ""
        if line:
            print("  " + line)
    else:
        print_vars(files, long_names=True, grouped=True, indent="  ")
    # variáveis: confirma cada uma e resolve a tabela quando houver mais de uma
    chosen = []
    while not chosen:
        for spec in _ask("Variável(is), separadas por espaço (ex.: tas ou ta:day)").split():
            var, _, tab = spec.partition(":")
            tabs = sorted({f.table for f in files if f.variable == var})
            if not tabs:
                print(f"  '{var}' não existe nesta rodada; ignorada")
                continue
            if tab and tab not in tabs:
                print(f"  '{var}' não tem a tabela '{tab}'; opções: {', '.join(tabs)}")
                continue
            if not tab and len(tabs) > 1:
                tab = _ask(f"  '{var}' existe em {', '.join(tabs)}. Qual tabela", tabs[0])
                if tab not in tabs:
                    print(f"  tabela inválida; usando {tabs[0]}")
                    tab = tabs[0]
            chosen.append(f"{var}:{tab or tabs[0]}")
    a.var = chosen

    while True:
        bb = _ask("Área lon_min lat_min lon_max lat_max (vazio = domínio todo; 2 números = ponto lon lat)", "")
        try:
            nums = [float(x) for x in bb.replace(",", " ").split()]
        except ValueError:
            nums = None
        if nums is not None and len(nums) in (0, 2, 4):
            break
        print("  informe 4 números (caixa), 2 números (ponto) ou deixe vazio")
    if len(nums) == 4:
        a.bbox = nums
    elif len(nums) == 2:
        a.point = nums

    # período: não se aplica a campos fixos (tabelas fx/Ofx)
    if any(not spec.split(":")[1].lower().endswith("fx") for spec in chosen):
        for attr, msg in (("start", "Início (vazio = desde o começo)"), ("end", "Fim (vazio = até o final)")):
            while True:
                val = _ask(msg, "") or None
                try:
                    parse_time(val)
                    setattr(a, attr, val)
                    break
                except SubsetError as e:
                    print(f"  {e}")

    # níveis: só pergunta se alguma variável escolhida tiver dimensão vertical
    with_levels = {}
    for spec in chosen:
        var, _, tab = spec.partition(":")
        fe = next(f for f in files if f.variable == var and f.table == tab)
        info = _levels_of(usable_url(fe), fe.size)
        if info.get("dim"):
            with_levels[spec] = info
    if with_levels:
        for spec, info in with_levels.items():
            print(f"  níveis de {spec} ({info['dim']}, {info['units']}): "
                  + " ".join(f"{v:g}" for v in info["values"]))
        if len(with_levels) < len(chosen):
            sem = [sp for sp in chosen if sp not in with_levels]
            print(f"  ({', '.join(sem)} não tem níveis; a escolha vale só para as outras)")
        while True:
            lv = _ask("Níveis (ex.: 850 500, ou faixa 0-100; vazio = todos)", "").strip()
            m = re.fullmatch(r"\s*(-?[\d.]+)\s*(?:-|a|até)\s*(-?[\d.]+)\s*", lv)
            try:
                if m:
                    a.level_range = [float(m.group(1)), float(m.group(2))]
                elif lv:
                    a.levels = [float(x) for x in lv.replace(",", " ").split()]
                break
            except ValueError:
                print("  use números separados por espaço (850 500) ou uma faixa (0-100)")
    print("\nFormatos de saída: nc (NetCDF), grads (.ctl+.bin), bin (binário bruto), "
          "tif (GeoTIFF), cog (Cloud Optimized GeoTIFF), asc (ASCII Grid p/ GIS),\n"
          "  txt (ASCII c/ cabeçalho completo), csv, geojson, xml (metadados ISO 19139),\n"
          "  wms (pasta pronta p/ MapServer/GeoServer), png (mapa com título e escala), pnggeo (PNG georreferenciado).\n"
          "  tif, cog, asc, xml, wms, png e pnggeo geram uma imagem por tempo e nível")
    while True:
        fm = _ask("Formato(s), separados por espaço", "nc").replace(",", " ").split()
        bad = [x for x in fm if x not in FORMATS]
        if not bad:
            a.format = fm
            break
        print(f"  formato desconhecido: {', '.join(bad)}")
    a.output = _ask("Pasta de saída", a.output)
    a.source, a.run = src.name, run
    return a


def command_name(installed: str) -> str:
    """Como o programa foi chamado, para o uso e os exemplos do --help: o comando instalado
    pelo pip (sismom-subset), python sismom_subset.py ou python -m netcdf_subset_tools."""
    arg0 = sys.argv[0] if sys.argv and sys.argv[0] else ""
    base = os.path.basename(arg0)
    if not base.endswith(".py"):
        return installed
    if os.path.dirname(os.path.abspath(arg0)) == os.path.dirname(os.path.abspath(__file__)):
        mod = "netcdf_subset_tools" if base == "__main__.py" else f"netcdf_subset_tools.{base[:-3]}"
        return f"python -m {mod}"
    return f"python {base}"


def main(argv=None):
    name = command_name("sismom-subset")
    epilog = re.sub(r"(?m)^(\s+)sismom-subset(?=\s)", lambda m: m.group(1) + name,
                    __doc__.split("Exemplos:")[1])
    p = argparse.ArgumentParser(
        prog=name,
        description="Recorta NetCDF do SisMOM/CPTEC direto do servidor, sem baixar o arquivo inteiro.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=epilog)
    from . import __version__
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--sources", default=DEFAULT_SOURCES, help="arquivo YAML de fontes (padrão: $SISMOM_SOURCES ou o sources.yaml do pacote)")
    p.add_argument("--disco", metavar="DIR",
                   help="pasta local que espelha o servidor do SisMOM (padrão: $SISMOM_DISCO, ou "
                        "/pesq/dados/sismom/SisMOM/sismom_forecast ou /dados/sismom/SisMOM/sismom_forecast "
                        "quando existem); 'nenhum' lê do servidor")
    p.add_argument("--source", "-s", help="fonte (modelo) cadastrada no YAML, ex.: eta")
    p.add_argument("--run", "-r", default="latest",
                   help="rodada: 2026121500, 2026-12-15 ou latest (padrão)")
    p.add_argument("--var", "-v", nargs="+", help="variável(is); use var:tabela se houver mais de uma")
    p.add_argument("--table", help="tabela padrão (ex.: day, 6hrPlev, 1hr)")
    p.add_argument("--bbox", nargs=4, type=float, metavar=("LON_MIN", "LAT_MIN", "LON_MAX", "LAT_MAX"))
    p.add_argument("--lat", nargs=2, type=float, metavar=("MIN", "MAX"))
    p.add_argument("--lon", nargs=2, type=float, metavar=("MIN", "MAX"))
    p.add_argument("--point", nargs=2, type=float, metavar=("LON", "LAT"),
                   help="série no ponto de grade mais próximo")
    p.add_argument("--start", help="início UTC, inclusivo")
    p.add_argument("--end", help="fim UTC, inclusivo")
    p.add_argument("--step", type=int, default=1, help="1 a cada N passos de tempo")
    p.add_argument("--levels", nargs="+", type=float, help="níveis exatos (hPa, m...), ex.: 850 500")
    p.add_argument("--level-range", nargs=2, type=float, metavar=("MIN", "MAX"),
                   help="todos os níveis entre MIN e MAX (ex.: profundidade 0 100)")
    p.add_argument("-o", "--output", default=".",
                   help="pasta de saída (os arquivos vão para <pasta>/<rodada>/<formato>/), ou nome "
                        "do arquivo quando há uma variável; a extensão "
                        "(.nc .ctl .bin .tif .asc .txt .csv .geojson .png) define o formato se -f não for dado")
    p.add_argument("-f", "--format", nargs="+", metavar="FMT",
                   choices=list(FORMATS),
                   help="formato(s) de saída: nc (padrão), grads, bin, tif, cog, asc, txt, csv, geojson, "
                        "xml, wms, png, pnggeo. tif/cog/asc/xml/wms/png/pnggeo geram uma imagem por "
                        "tempo e nível. "
                        "Sem 'nc' na lista, só os formatos pedidos ficam na pasta")
    p.add_argument("--acumular", metavar="DURAÇÃO",
                   help="soma em janelas desta duração (ex.: 24h, 6h, 3d); precipitação sai em mm")
    p.add_argument("--acum-inicio", metavar="DATA",
                   help="início da primeira janela (padrão: --start ou o início dos dados)")
    p.add_argument("--acum-passo", metavar="DURAÇÃO",
                   help="avanço entre inícios de janela (padrão: a própria duração, janelas sem sobreposição)")
    p.add_argument("--acum-unidade", metavar="UNIDADE",
                   help="unidade dos valores, quando o arquivo não informa ou informa errado (ex.: m, mm, 'kg m-2 s-1')")
    p.add_argument("--acum-tipo", choices=["total", "taxa", "acumulado"],
                   help="o que cada valor é: total no intervalo, taxa média ou acumulado que zera a cada --acum-zera")
    p.add_argument("--acum-zera", metavar="DURAÇÃO", help="com --acum-tipo acumulado: período do zeramento (ex.: 24h)")
    p.add_argument("--undef", type=float, help="valor de dado ausente nos formatos convertidos")
    p.add_argument("--csv-sem-cabecalho", action="store_true",
                   help="CSV só com a linha de colunas (sem as linhas '#' da grade)")
    p.add_argument("--paleta", choices=["operacional", "auto"], default="operacional",
                   help="cores dos PNG: as das figuras operacionais do SisMOM, quando a variável tem uma "
                        "(padrão), ou escala automática pelos valores do recorte")
    p.add_argument("--interpolar", action="store_true",
                   help="PNG: interpola entre os pontos de grade (contornos preenchidos, como o "
                        "shaded do GrADS) em vez de pintar uma caixa com o valor de cada ponto")
    p.add_argument("--max-gb", type=float, default=3.0,
                   help="aborta se precisar ler mais que isso do servidor (0 = sem limite)")
    p.add_argument("--concurrency", type=int,
                   help="requisições simultâneas ao servidor, somando todas as variáveis "
                        "(padrão: 4 por núcleo, de 8 até o teto de conexões, 32, ou $SISMOM_CONCURRENCY)")
    p.add_argument("-j", "--jobs", type=int,
                   help="variáveis processadas em paralelo (padrão: metade dos núcleos, até 8, "
                        "limitado pela memória livre, ou $SISMOM_JOBS)")
    p.add_argument("--mem-gb", type=float,
                   help="memória para os lotes de blocos, em GB (padrão: 40%% da memória livre, "
                        "ou $SISMOM_MEM_GB)")
    p.add_argument("--flat", action="store_true",
                   help="grava tudo direto na pasta do -o (por padrão: <saída>/<rodada>/<formato>/)")
    p.add_argument("--no-stream", action="store_true",
                   help="baixa o recorte inteiro antes de converter (por padrão, tif/cog/png/pnggeo/asc/xml "
                        "de recortes grandes são gerados por blocos de tempo enquanto o resto baixa)")
    p.add_argument("--hardware", action="store_true",
                   help="mostra o paralelismo escolhido para esta máquina e sai")
    p.add_argument("--no-cache", action="store_true",
                   help="não usa nem grava o cache local de listagens e metadados")
    p.add_argument("--refresh-cache", action="store_true",
                   help="ignora o cache desta vez e o regrava com o que vier do servidor")
    p.add_argument("--clear-cache", action="store_true", help="apaga o cache local e sai")
    p.add_argument("--complevel", type=int, default=4, help="compressão da saída (0-9)")
    p.add_argument("--list-sources", action="store_true", help="lista as fontes e sai")
    p.add_argument("--list-runs", action="store_true", help="lista as rodadas da fonte e sai")
    p.add_argument("--list-vars", action="store_true", help="lista as variáveis da rodada e sai")
    p.add_argument("-l", "--long-names", action="store_true",
                   help="em --list-vars, mostra o nome longo e a unidade de cada variável")
    p.add_argument("--short-names", action="store_true",
                   help="no modo interativo, lista só var:tabela (sem nomes longos, mais rápido)")
    p.add_argument("--info", action="store_true", help="mostra domínio/tempos/níveis e sai")
    p.add_argument("--list-levels", action="store_true",
                   help="lista os níveis verticais de todos os arquivos da rodada e sai")
    p.add_argument("--dry-run", action="store_true", help="só estima o volume a ler")
    p.add_argument("-i", "--interactive", action="store_true", help="escolhe tudo por menus")
    p.add_argument("-q", "--quiet", action="store_true")
    argv = sys.argv[1:] if argv is None else argv
    a = p.parse_args(argv)
    global CSV_HEADER, PALETAS_OPERACIONAIS, PNG_INTERPOLADO
    CSV_HEADER = not a.csv_sem_cabecalho
    PALETAS_OPERACIONAIS = a.paleta == "operacional"
    PNG_INTERPOLADO = a.interpolar
    CACHE["on"] = not a.no_cache
    CACHE["refresh"] = a.refresh_cache
    if a.clear_cache:
        n = clear_cache()
        print(f"cache apagado: {CACHE_DIR} ({n} arquivo(s))")
        return 0
    log = (lambda *x: None) if a.quiet else (lambda *x: print(*x, file=sys.stderr))
    if a.hardware:
        tn = auto_tuning(len(a.var) if a.var else MAX_JOBS, a.jobs, a.concurrency, a.mem_gb)
        print(tn.describe().replace(" -> ", "\n  -> ").replace("hardware: ", "esta máquina: "))
        print(f"  lotes por variável: até {tn.per_job_budget() / 2**20:.0f} MB, "
              f"{tn.per_job_concurrency()} conexões cada")
        return 0
    if a.disco is not None:
        usar_disco(a.disco)
    sources = load_sources(a.sources)

    if a.list_sources:
        for n, s in sources.items():
            raiz = s.disk_root()
            print(f"{n:14s} {s.description}\n{'':14s} {raiz or s.base_url}{s.path}")
        return 0
    if a.interactive or not argv:
        if not sys.stdin.isatty() and not a.interactive:
            p.error("informe --source (ou use -i em um terminal)")
        a = interactive(sources, a)
    if not a.source:
        p.error("informe --source. Fontes: " + ", ".join(sources))
    if a.source not in sources:
        raise SubsetError(f"fonte '{a.source}' não cadastrada. Opções: {', '.join(sources)}")
    src = sources[a.source]

    if a.list_runs:
        print("\n".join(src.runs()))
        return 0
    run = parse_run(a.run, src)
    if a.list_levels:
        list_levels(src, run)
        return 0
    if a.list_vars:
        files = src.files(run)
        if not files:
            raise SubsetError(f"rodada {run} sem arquivos em {src.run_url(run)}")
        print_vars(files, a.long_names)
        return 0
    if not a.var:
        p.error("informe --var (ou --list-vars para ver as opções)")
    numeros = [v for v in a.var if re.fullmatch(r"[-+]?\d+(\.\d*)?", v.partition(":")[0])]
    if numeros:
        # --var aceita vários nomes: números soltos depois dele são coordenadas que perderam
        # a opção (ex.: um "> " colado no início da linha de continuação, que o shell lê
        # como redirecionamento e que leva junto o --bbox)
        p.error(f"--var recebeu números ({' '.join(numeros)}): parecem coordenadas sem a opção "
                "(--bbox, --lat, --lon ou --point). Se a linha foi copiada com '> ' no início, "
                "o shell tomou o '>' como redirecionamento e gravou a saída num arquivo com o "
                "nome da opção seguinte")

    q = Query(start=parse_time(a.start), end=parse_time(a.end), step=a.step,
              levels=a.levels, level_range=tuple(a.level_range) if a.level_range else None)
    if a.bbox:
        q.lon_min, q.lat_min, q.lon_max, q.lat_max = a.bbox
    if a.lat:
        q.lat_min, q.lat_max = a.lat
    if a.lon:
        q.lon_min, q.lon_max = a.lon
    if a.point:
        q.lon_min = q.lon_max = a.point[0]
        q.lat_min = q.lat_max = a.point[1]
    if a.acumular:
        from .acumulado import AcumuloError, duracao
        if (a.step or 1) > 1:
            # cada valor é o total no intervalo do registro: pular tempos deixaria buracos na soma
            raise SubsetError("--step não combina com --acumular: o acumulado precisa de todos os tempos")
        try:
            duracao(a.acumular)
            if a.acum_passo:
                duracao(a.acum_passo)
            ini = parse_time(a.acum_inicio)
            if ini is not None and (q.start is None or q.start > ini):
                q.start = ini  # o recorte precisa começar na primeira janela
            if a.acum_tipo == "acumulado" or a.acum_zera:
                if q.start is not None:  # um zeramento antes, para tirar as diferenças
                    q.start = q.start - duracao(a.acum_zera or "24h")
        except AcumuloError as e:
            raise SubsetError(str(e))

    ext_fmt = {".nc": "nc", ".ctl": "grads", ".bin": "bin", ".tif": "tif", ".tiff": "tif",
               ".asc": "asc", ".txt": "txt", ".csv": "csv", ".geojson": "geojson", ".json": "geojson",
               ".png": "png"}
    out_ext = os.path.splitext(a.output)[1].lower()
    single_file = len(a.var) == 1 and out_ext in ext_fmt
    if single_file and not a.format:
        a.format = [ext_fmt[out_ext]]  # -o recorte.tif já escolhe o formato
    if not single_file and not (a.info or a.dry_run):
        os.makedirs(a.output, exist_ok=True)
    log(f"fonte {src.name}, rodada {run} ({'disco ' + src.run_path(run) if em_disco(src.run_path(run)) else 'servidor'})")
    global TUNING
    TUNING = auto_tuning(1 if a.info else len(a.var), a.jobs, a.concurrency, a.mem_gb)
    if a.concurrency and a.concurrency > TUNING.max_conn:
        log(f"aviso: --concurrency {a.concurrency} limitado ao teto de {TUNING.max_conn} conexões "
            "(SISMOM_MAX_CONNECTIONS)")
    if not (a.info or a.dry_run):
        log(TUNING.describe())
    errors = 0
    jobs = TUNING.jobs
    a.concurrency, a.mem_budget = TUNING.concurrency, TUNING.mem_budget
    if jobs == 1 or a.info:
        for spec in a.var:
            try:
                run_one(src, run, spec, a, q, log, a.output, single_file)
            except SubsetError as e:
                if len(a.var) == 1:
                    raise
                errors += 1
                print(f"erro em {spec}: {e}", file=sys.stderr)
        return 1 if errors else 0

    # várias variáveis em paralelo: a rede de uma se sobrepõe à leitura de metadados,
    # à descompressão e à conversão das outras; as conexões são divididas entre elas
    from concurrent.futures import ThreadPoolExecutor
    a.parallel = True
    _H5["lock"] = True
    a.concurrency, a.mem_budget = TUNING.per_job_concurrency(), TUNING.per_job_budget()
    src.files(run)  # listagem uma vez só, antes das threads
    with ThreadPoolExecutor(jobs) as ex:
        futs = {spec: ex.submit(run_one, src, run, spec, a, q, log, a.output, single_file)
                for spec in a.var}
        for spec, fut in futs.items():
            try:
                fut.result()
            except (SubsetError, ConvertError) as e:
                errors += 1
                print(f"erro em {spec}: {e}", file=sys.stderr)
    return 1 if errors else 0


def cli():
    """Ponto de entrada do comando sismom-subset."""
    try:
        sys.exit(main())
    except SubsetError as e:
        print(f"erro: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:  # saída cortada por head/less
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)


if __name__ == "__main__":
    cli()

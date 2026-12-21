#!/usr/bin/env python3
"""Conversão de NetCDF (recortes do sismom-subset ou qualquer NetCDF CF em grade lat/lon)
para formatos binários e GIS. O código da conversão fica em subset.py; este arquivo
é só a linha de comando para converter arquivos que já existem.

Formatos de saída:
    grads    binário GrADS (.bin, float32) + descritor .ctl
    bin      binário bruto (_raw.bin, float32 little-endian, ordem C) + metadados _raw.json
    tif      GeoTIFF, uma imagem por tempo e nível, EPSG:4326  [requer rasterio]
    cog      Cloud Optimized GeoTIFF, uma imagem por tempo e nível  [requer rasterio]
    asc      Esri ASCII Grid (.asc + .prj + .aux.xml com variável/unidade/tempo), um por tempo/nível
    txt      ASCII com cabeçalho completo da grade e um bloco por tempo/nível
    csv      tabela longa: time, nível, lat, lon, valor
    geojson  pontos de grade, com "bbox", "crs" e a descrição da grade em "grid"
    xml      metadados ISO 19115/19139, um .xml por tempo e nível
    wms      pasta pronta para WMS (COGs + XML + mapfile do MapServer + ImageMosaic/SLD/script do GeoServer)

Uso:
    sismom-convert recorte.nc --to grads tif csv          (instalado via pip)
    python sismom_convert.py saida/*.nc --to tif -o gis/  (na pasta do repositório)

Como biblioteca:
    from netcdf_subset_tools import convert
    convert("recorte.nc", ["grads", "tif"], out_dir="saida")
"""
import argparse
import os
import sys
import warnings

from . import subset as _subset
from .subset import DESCRIPTIONS, FORMATS, ConvertError, command_name, convert


def main(argv=None):
    name = command_name("sismom-convert")
    p = argparse.ArgumentParser(
        prog=name,
        description="Converte NetCDF (lat/lon) para binário (GrADS, bruto) e formatos GIS.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="formatos:\n" + "\n".join(f"  {k:8s} {v}" for k, v in DESCRIPTIONS.items() if k != "nc")
        + f"\n\nexemplos:\n  {name} recorte.nc --to grads tif csv\n  {name} saida/*.nc --to tif -o gis/"
        + f"\n  {name} recorte.nc --to grads --undef=-9.99e8"
        + f"\n  {name} eta_pr.nc --acumular 24h --acum-passo 6h --acum-unidade m --to png")
    from . import __version__
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("files", nargs="+", help="arquivo(s) NetCDF")
    p.add_argument("--to", "-t", nargs="+", choices=[x for x in FORMATS if x != "nc"],
                   metavar="FORMATO", help=" ".join(x for x in FORMATS if x != "nc"))
    p.add_argument("--acumular", metavar="DURAÇÃO",
                   help="antes de converter, soma em janelas desta duração (ex.: 24h); grava <arquivo>_acum24h.nc")
    p.add_argument("--acum-inicio", metavar="DATA", help="início da primeira janela (padrão: início dos dados)")
    p.add_argument("--acum-passo", metavar="DURAÇÃO", help="avanço entre janelas (padrão: a duração)")
    p.add_argument("--acum-unidade", metavar="UNIDADE", help="unidade dos valores, se o arquivo não informa (ex.: m)")
    p.add_argument("--acum-tipo", choices=["total", "taxa", "acumulado"], help="o que cada valor é")
    p.add_argument("--acum-zera", metavar="DURAÇÃO", help="com --acum-tipo acumulado: período do zeramento")
    p.add_argument("-o", "--output", help="pasta de saída (padrão: a do arquivo de entrada)")
    p.add_argument("--var", help="variável a converter (padrão: a principal)")
    p.add_argument("--undef", type=float,
                   help="valor para dado ausente (padrão: _FillValue no binário, -9999 nos rasters e no txt, vazio no CSV)")
    p.add_argument("--paleta", choices=["operacional", "auto"], default="operacional",
                   help="cores dos PNG: as das figuras operacionais do SisMOM, quando a variável tem uma "
                        "(padrão), ou escala automática pelos valores do recorte")
    p.add_argument("--interpolar", action="store_true",
                   help="PNG: interpola entre os pontos de grade (contornos preenchidos, como o "
                        "shaded do GrADS) em vez de pintar uma caixa com o valor de cada ponto")
    p.add_argument("--csv-sem-cabecalho", action="store_true",
                   help="CSV só com a linha de colunas (sem as linhas '#' da grade)")
    a = p.parse_args(argv)
    if not a.to and not a.acumular:
        p.error("informe --to (e/ou --acumular)")
    _subset.CSV_HEADER = not a.csv_sem_cabecalho
    _subset.PALETAS_OPERACIONAIS = a.paleta == "operacional"
    _subset.PNG_INTERPOLADO = a.interpolar
    warnings.formatwarning = lambda msg, *args, **kw: f"aviso: {msg}\n"
    rc = 0
    for path in a.files:
        try:
            if a.acumular:
                from .acumulado import AcumuloError, acumular, duracao, rotulo
                cfg = {k: v for k, v in (("unidade", a.acum_unidade), ("tipo", a.acum_tipo),
                                         ("zera", a.acum_zera)) if v}
                stem = os.path.splitext(os.path.basename(path))[0] + f"_acum{rotulo(duracao(a.acumular))}"
                dst = os.path.join(a.output or os.path.dirname(os.path.abspath(path)), stem + ".nc")
                try:
                    acumular(path, dst, a.acumular, inicio=_subset.parse_time(a.acum_inicio),
                             passo=a.acum_passo, cfg=cfg, var=a.var,
                             log=lambda *x: print(*x, file=sys.stderr))
                except AcumuloError as e:
                    raise ConvertError(f"acumulado: {e}")
                print(dst)
                path = dst
            for out in convert(path, a.to or [], a.output, a.var, a.undef):
                print(out)
        except (ConvertError, _subset.SubsetError) as e:
            print(f"erro em {path}: {e}", file=sys.stderr)
            rc = 1
    return rc


def cli():
    """Ponto de entrada do comando sismom-convert."""
    sys.exit(main())


if __name__ == "__main__":
    cli()

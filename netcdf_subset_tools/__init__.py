"""NetCDF Subset Tools: recorte e conversão dos NetCDF do SisMOM (CPTEC/INPE).

Comandos instalados pelo pip: sismom-subset (recorte) e sismom-convert (conversão).

Como biblioteca:
    from netcdf_subset_tools import convert
    convert("recorte.nc", ["grads", "tif"], out_dir="saida")
"""
__version__ = "1.17"

from .subset import DEFAULT_SOURCES, FORMATS, PACKAGE_SOURCES, ConvertError, SubsetError, convert, load_sources  # noqa: E402

__all__ = ["__version__", "DEFAULT_SOURCES", "FORMATS", "PACKAGE_SOURCES", "ConvertError", "SubsetError", "convert", "load_sources"]

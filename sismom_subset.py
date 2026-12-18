#!/usr/bin/env python3
"""Atalho para rodar o recorte sem instalar o pacote: python sismom_subset.py ...

O código fica em netcdf_subset_tools/subset.py. Instalado via pip, use o comando sismom-subset.
Importado (from sismom_subset import convert), este módulo é o próprio netcdf_subset_tools.subset.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netcdf_subset_tools import subset as _subset  # noqa: E402

if __name__ == "__main__":
    _subset.cli()
else:
    sys.modules[__name__] = _subset

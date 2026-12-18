#!/usr/bin/env python3
"""Atalho para rodar a conversão sem instalar o pacote: python sismom_convert.py ...

O código fica em netcdf_subset_tools/converter.py. Instalado via pip, use o comando sismom-convert.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netcdf_subset_tools import converter as _convert  # noqa: E402

if __name__ == "__main__":
    _convert.cli()
else:
    sys.modules[__name__] = _convert

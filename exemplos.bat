@echo off
rem Exemplos de extracao e conversao do sismom_subset.py (rodada 2026121500).
rem Rode na pasta do repositorio (onde estao sismom_subset.py, sismom_convert.py e netcdf_subset_tools\).
rem Com o pacote instalado via pip, troque "%PY% sismom_subset.py" por sismom-subset e "%PY% sismom_convert.py" por sismom-convert.
rem Os resultados vao para a pasta saida\.
chcp 65001 > nul
set PY=python

rem ---------- Extração
echo == e01: Eta: temperatura a 2 m na região de SP, 24 h horárias (NetCDF)
%PY% sismom_subset.py -s eta -r 2026121500 -v tas --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-16T00 -o saida/eta
if errorlevel 1 echo   (erro no exemplo e01)

echo == e02: Eta: chuva horária num ponto (cidade de São Paulo), 3 dias (CSV)
%PY% sismom_subset.py -s eta -r 2026121500 -v pr --point -46.63 -23.55 --start 2026-12-15 --end 2026-12-18 -o saida/eta/chuva_sp.csv
if errorlevel 1 echo   (erro no exemplo e02)

echo == e03: Eta: vento e temperatura em 850 e 500 hPa na Região Sul, de 6 em 6 h (3 variáveis em paralelo)
%PY% sismom_subset.py -s eta -r 2026121500 -v ua va ta --levels 850 500 --bbox -58 -34 -48 -22 --start 2026-12-15 --end 2026-12-17 -o saida/eta
if errorlevel 1 echo   (erro no exemplo e03)

echo == e04: BESM atmosfera: precipitação diária sobre a América do Sul, 10 dias
%PY% sismom_subset.py -s besm-atmos -r 2026121500 -v pr:day --bbox -82 -56 -34 13 --start 2026-12-16 --end 2026-12-25 -o saida/besm
if errorlevel 1 echo   (erro no exemplo e04)

echo == e05: BESM oceano: temperatura do mar de 0 a 100 m no Atlântico Sul, 5 dias
%PY% sismom_subset.py -s besm-ocean -r 2026121500 -v thetao --level-range 0 100 --bbox -50 -35 -20 -5 --start 2026-12-16 --end 2026-12-20 -o saida/besm
if errorlevel 1 echo   (erro no exemplo e05)

echo == e06: BESM oceano: TSM no Pacífico equatorial, caixa que cruza a linha de data
%PY% sismom_subset.py -s besm-ocean -r 2026121500 -v tos --bbox 160 -10 -160 10 --start 2026-12-16 --end 2026-12-20 -o saida/besm
if errorlevel 1 echo   (erro no exemplo e06)

echo == e07: MOM regional: perfil de temperatura de 0 a 200 m num ponto ao largo de Salvador, 12 h
%PY% sismom_subset.py -s mom-regional -r 2026121500 -v thetao --point -37.5 -13.5 --level-range 0 200 --start 2026-12-15T00 --end 2026-12-15T12 --step 6 -o saida/mom/perfil_salvador.csv
if errorlevel 1 echo   (erro no exemplo e07)

echo == e08: Campo fixo: orografia do Eta na região de SP (GeoTIFF)
%PY% sismom_subset.py -s eta -r 2026121500 -v orog:fx --bbox -48 -25 -44 -21 -o saida/eta/orografia_sp.tif
if errorlevel 1 echo   (erro no exemplo e08)

echo == e09: Estimar antes de baixar: um mês inteiro de umidade específica 3D
%PY% sismom_subset.py -s eta -r 2026121500 -v hus --bbox -48 -25 -44 -21 --dry-run
if errorlevel 1 echo   (erro no exemplo e09)

rem ---------- Conversão no próprio recorte (-f)
echo == c01: GrADS: temperatura a 2 m, de 3 em 3 h
%PY% sismom_subset.py -s eta -r 2026121500 -v tas --bbox -48 -25 -44 -21 --start 2026-12-15 --end 2026-12-16 --step 3 -f grads -o saida/grads
if errorlevel 1 echo   (erro no exemplo c01)

echo == c02: GeoTIFF e COG para QGIS ou WebGIS: um arquivo por horário
%PY% sismom_subset.py -s eta -r 2026121500 -v tas --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-15T06 --step 3 -f tif cog -o saida/gis
if errorlevel 1 echo   (erro no exemplo c02)

echo == c03: ASCII Grid + metadados ISO 19139: temperatura em 850 e 200 hPa, 2 dias
%PY% sismom_subset.py -s besm-atmos -r 2026121500 -v ta:day --levels 850 200 --bbox -80 -40 -30 10 --start 2026-12-16 --end 2026-12-17 -f asc xml -o saida/gis
if errorlevel 1 echo   (erro no exemplo c03)

echo == c04: ASCII com cabeçalho completo da grade e CSV
%PY% sismom_subset.py -s eta -r 2026121500 -v pr --bbox -47 -24 -46 -23 --start 2026-12-15T00 --end 2026-12-15T05 -f txt csv -o saida/texto
if errorlevel 1 echo   (erro no exemplo c04)

echo == c05: GeoJSON para mapas web (Leaflet, OpenLayers): TSM ao largo de Salvador
%PY% sismom_subset.py -s mom-regional -r 2026121500 -v tos --bbox -38.5 -13.5 -38.0 -13.0 --start 2026-12-15T00 --end 2026-12-15T06 --step 3 -f geojson -o saida/web
if errorlevel 1 echo   (erro no exemplo c05)

echo == c06: Binário bruto float32 + JSON, para Fortran/C/Python
%PY% sismom_subset.py -s eta -r 2026121500 -v ps --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-15T03 -f bin --undef -999 -o saida/bin
if errorlevel 1 echo   (erro no exemplo c06)

echo == c07: Pacote WMS (MapServer/GeoServer) com tempo e nível
%PY% sismom_subset.py -s besm-atmos -r 2026121500 -v ta:day --levels 850 200 --bbox -80 -40 -30 10 --start 2026-12-16 --end 2026-12-18 -f wms -o saida/wms
if errorlevel 1 echo   (erro no exemplo c07)

echo == c09: Mapas PNG: chuva diária na América do Sul, um mapa por dia
%PY% sismom_subset.py -s besm-atmos -r 2026121500 -v pr:day --bbox -82 -56 -34 13 --start 2026-12-16 --end 2026-12-18 -f png -o saida/png
if errorlevel 1 echo   (erro no exemplo c09)

echo == c10: PNG georreferenciado para sobrepor no QGIS ou num mapa web
%PY% sismom_subset.py -s eta -r 2026121500 -v ua --levels 850 --bbox -58 -34 -48 -22 --start 2026-12-15T00 --end 2026-12-15T06 -f pnggeo -o saida/png
if errorlevel 1 echo   (erro no exemplo c10)

echo == c08: Vários formatos de uma vez, mantendo o NetCDF
%PY% sismom_subset.py -s eta -r 2026121500 -v tas pr --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-15T02 -f nc grads csv -o saida/varios
if errorlevel 1 echo   (erro no exemplo c08)

rem ---------- Conversao de NetCDF existentes (sismom_convert.py)
echo == k01: Converter um NetCDF que já existe para COG e XML
%PY% sismom_convert.py saida/eta/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600.nc --to cog xml -o saida/convertidos
if errorlevel 1 echo   (erro no exemplo k01)

echo == k02: Converter vários NetCDF para GrADS, com outro undef
%PY% sismom_convert.py saida/besm/besm-atmos_pr_day_2026121500_lat-56_13_lon-82_-34_2026121600-2026122500.nc --to grads --undef=-9.99e8 -o saida/convertidos
if errorlevel 1 echo   (erro no exemplo k02)

echo pronto: veja a pasta saida\
pause

# NetCDF Subset Tools

Ferramentas para recortar e converter os NetCDF do SisMOM: o script `sismom_subset.py` (comando `sismom-subset`), o conversor `sismom_convert.py` (comando `sismom-convert`), instaláveis com o pip, o manual e a API HTTP do Eta.

Script de linha de comando que recorta por **área, período e nível** os NetCDF do SisMOM (CPTEC/INPE), direto do servidor, sem baixar os arquivos inteiros. As fontes (modelos) ficam cadastradas em `netcdf_subset_tools/sources.yaml`.

## Estrutura do repositório

| Caminho | Conteúdo |
|---|---|
| `netcdf_subset_tools/` | pacote Python: `subset.py` (recorte e conversão), `converter.py` (conversão de NetCDF que já existem), `sources.yaml` (cadastro das fontes: Eta, BESM atmosfera, BESM oceano, MOM regional) e `contornos.json.gz` (costa, fronteiras e estados do Brasil, Natural Earth 1:50 m, domínio público, para os mapas PNG) |
| `sismom_subset.py`, `sismom_convert.py` | atalhos para rodar da pasta do repositório sem instalar (`sismom-subset ...`) |
| `pyproject.toml` | empacotamento para o pip (comandos `sismom-subset` e `sismom-convert`) |
| `exemplos.sh`, `exemplos.bat` | roteiro com 21 exemplos de extração e conversão |
| `docs/` | manual e lista de níveis (Markdown, HTML e PDF); `docs/build.sh` regenera o HTML e o PDF |
| `api/` | API HTTP (FastAPI) de recorte do Eta, com testes e Dockerfile |
| `CHANGELOG.md` | histórico de versões |

## Instalação

Com o pip, direto do GitHub (Python 3.10 ou mais novo):

```bash
pip install "netcdf-subset-tools[all] @ git+https://github.com/JorgeLGomes/netcdf-subset-tools"
```

Isso instala as dependências e cria os comandos `sismom-subset` (recorte) e `sismom-convert` (conversão de NetCDF que já existem). Os extras são opcionais: `[gis]` instala o `rasterio` (GeoTIFF, COG, XML e WMS), `[mapas]` instala o `matplotlib` (mapas PNG) e `[all]` instala os dois. Sem extras:

```bash
pip install git+https://github.com/JorgeLGomes/netcdf-subset-tools
```

A tag **`stable`** sempre aponta para a versão estável mais recente (hoje, a v1.21), e é a forma recomendada para distribuir:

```bash
pip install "netcdf-subset-tools[all] @ git+https://github.com/JorgeLGomes/netcdf-subset-tools@stable"
pip install --upgrade "netcdf-subset-tools[all] @ git+https://github.com/JorgeLGomes/netcdf-subset-tools@stable"   # atualizar
```

Sem tag, instala o estado atual da `main`, que pode ter mudanças ainda não lançadas. Para fixar uma versão, use a tag dela (`...netcdf-subset-tools@v1.21`). Também dá para instalar o arquivo `.whl` anexado a cada [release](https://github.com/JorgeLGomes/netcdf-subset-tools/releases) (`pip install netcdf_subset_tools-1.21-py3-none-any.whl`), ou a partir de um clone, com `pip install ".[all]"` (ou `pip install -e ".[all]"` para desenvolver).

Depois de instalar:

```bash
sismom-subset --version          # versão instalada
sismom-subset                    # modo interativo
sismom-subset --list-sources
sismom-convert recorte.nc --to grads tif
```

Sem instalar, rode da pasta do repositório: `pip install -r requirements.txt` e depois `python sismom_subset.py ...` ou `python sismom_convert.py ...`. Os exemplos deste README e do manual usam `sismom-subset` e `sismom-convert`; sem instalar, troque por `python sismom_subset.py` e `python sismom_convert.py`, com as mesmas opções.

## Fontes cadastradas

| Fonte | Conteúdo | Tabelas |
|---|---|---|
| `eta` | Eta regional, atmosfera, 10 km (0,1°) | 1hr, 6hrPlevPt, fx |
| `besm-atmos` | BESM global, atmosfera (~1,9°) | 6hrPlev, 6hrPlevPt, day, fx |
| `besm-ocean` | BESM global, oceano e gelo (MOM6) | Oday, SIday, Ofx |
| `mom-regional` | MOM6 regional, Atlântico Sul tropical (1/28°) | Ohr, Oday, Ofx |

Para cadastrar uma fonte nova, escreva um YAML só com ela (no mesmo servidor, basta `sources: {wrf: {path: "{run}/regional/wrf/"}}`) e indique o arquivo com `--sources minhas_fontes.yaml` ou com a variável de ambiente `SISMOM_SOURCES`. Ele se soma ao `sources.yaml` do pacote: fontes de mesmo nome mudam só nos campos escritos, `fonte: null` tira uma fonte e `substituir: true` faz o arquivo valer sozinho. Também dá para mudar `base_url`, `runs_url`, `run_regex` e `filename_regex`. O `path` aceita `{run}`, `{yyyy}`, `{mm}`, `{dd}` e `{hh}`.

## Uso

Sem argumentos, o script abre um **modo interativo**: você escolhe a fonte, a rodada, a variável, a área, o período e os níveis. A lista de variáveis mostra o nome longo e a unidade de cada uma (use `--short-names` para a lista curta). A pergunta de níveis só aparece para variáveis com dimensão vertical, e a de período é pulada para campos fixos.

O manual completo está em [`docs/manual.pdf`](docs/manual.pdf) e [`docs/manual.html`](docs/manual.html), e a lista de níveis de cada arquivo em [`docs/niveis.pdf`](docs/niveis.pdf). O roteiro `exemplos.sh` (Linux/macOS) ou `exemplos.bat` (Windows) roda 21 exemplos de extração e conversão e grava tudo em `saida/`.

```bash
sismom-subset
```

Pela linha de comando:

```bash
sismom-subset --list-sources
sismom-subset -s eta --list-runs
sismom-subset -s besm-atmos -r 2026-12-15 --list-vars
sismom-subset -s eta --list-vars -l          # com nome longo e unidade
sismom-subset -s besm-ocean --list-levels    # níveis de todos os arquivos
sismom-subset -s besm-atmos --var ta:day --info

# Eta: temperatura a 2 m, região de SP, 1 a cada 3 h no primeiro dia
sismom-subset -s eta -r 2026121500 --var tas --bbox -48 -25 -44 -21 \
    --start 2026-12-15T00 --end 2026-12-16T00 --step 3

# BESM atmosfera: temperatura e precipitação diárias, 850 e 200 hPa
sismom-subset -s besm-atmos --var ta:day pr:day --levels 850 200 \
    --bbox -80 -40 -30 10 -o saida/

# Oceano global: temperatura até 100 m de profundidade
sismom-subset -s besm-ocean --var thetao --bbox -50 -30 -30 -10 --level-range 0 100

# MOM regional: série num ponto
sismom-subset -s mom-regional --var thetao --point -38.4 -13.1 --level-range 0 100 \
    --start 2026-12-15 --end 2026-12-16

# Eta: chuva acumulada em 24 h, nova janela a cada 6 h a partir de 15/12 12Z, com mapas
sismom-subset -s eta --var pr --bbox -50 -25 -40 -15 --acumular 24h \
    --acum-inicio 2026-12-15T12 --acum-passo 6h --end 2026-12-18 -f nc png -o saida/
```

| Opção | O que faz |
|---|---|
| `-s/--source` | fonte do YAML |
| `-r/--run` | rodada: `2026121500`, `2026-12-15` ou `latest` (padrão) |
| `-v/--var` | uma ou mais variáveis; use `var:tabela` quando a variável existe em mais de uma tabela (ex.: `tas:day`) |
| `--table` | tabela padrão para todas as variáveis |
| `--bbox LON_MIN LAT_MIN LON_MAX LAT_MAX` | área. Aceita longitude −180..180 ou 0..360 e caixas que cruzam a linha de data |
| `--lat`, `--lon` | limites separados |
| `--point LON LAT` | ponto de grade mais próximo |
| `--start`, `--end` | período UTC, inclusivo |
| `--step N` | 1 a cada N passos de tempo |
| `--levels` | níveis exatos (hPa na atmosfera, metros no oceano) |
| `--level-range MIN MAX` | todos os níveis no intervalo |
| `-o` | pasta de saída, ou um arquivo (`.nc`, `.tif`, `.csv`...) quando é só uma variável. Numa pasta, os arquivos vão para `<pasta>/<rodada>/<formato>/` (ex.: `saida/2026121800/png/`); `--flat` grava tudo direto na pasta |
| `-f/--format` | `nc` (padrão), `grads`, `bin`, `tif`, `cog`, `asc`, `txt`, `csv`, `geojson`, `xml`, `wms`, `png`, `pnggeo` |
| `-j/--jobs`, `--concurrency`, `--mem-gb` | variáveis em paralelo, conexões ao servidor e memória dos lotes (padrão: ajuste automático à máquina; `--hardware` mostra os valores) |
| `--no-cache`, `--refresh-cache`, `--clear-cache` | controle do cache local de metadados |
| `--dry-run` | só estima o volume |
| `-l/--long-names` | em `--list-vars`, mostra o nome longo e a unidade |
| `--list-levels` | lista os níveis verticais de todos os arquivos da rodada |
| `--short-names` | modo interativo sem nomes longos |
| `--max-gb` | limite de leitura do servidor por variável (padrão 3 GB, comprimido; 0 = sem limite) |
| `--acumular DURAÇÃO`, `--acum-inicio`, `--acum-passo` | soma em janelas (ex.: chuva em 24 h, nova janela a cada 6 h), em mm (veja o manual) |
| `--interpolar` | PNG em contornos preenchidos, interpolados entre os pontos de grade (como o shaded do GrADS), em vez de uma caixa com o valor de cada ponto |
| `--paleta auto` | PNG com escala automática pelos valores do recorte (por padrão, as variáveis com figura operacional do SisMOM usam as cores e os níveis dela) |
| `--no-stream` | baixa tudo antes de converter (por padrão, tif/cog/png/pnggeo/asc/xml de recortes grandes são gerados por blocos de tempo enquanto o resto baixa) |

As coordenadas são detectadas pelos atributos CF, então funcionam tanto `lat`/`lon` quanto `yh`/`xh`/`xq` e `lev`/`z_l`. O script preserva os atributos, o `_FillValue` e o `time_bnds`. Quando um período está dividido em vários arquivos, ele junta todos no eixo do tempo.

## Uso interno no INPE: leitura direta do disco

Nas máquinas do INPE, os arquivos do servidor já estão num disco compartilhado, com a mesma árvore de pastas:

| Máquina | Pasta |
|---|---|
| cluster | `/pesq/dados/sismom/SisMOM/sismom_forecast` |
| outras servidoras | `/dados/sismom/SisMOM/sismom_forecast` |

Quando uma dessas pastas existe, o `sismom-subset` lê dali as rodadas, as listagens e os blocos de cada arquivo, sem passar pela rede. Nada muda nos comandos; a primeira linha do log diz de onde a rodada está sendo lida (`fonte eta, rodada 2026122100 (disco /pesq/dados/...)`). Para usar outra pasta (outra montagem ou um espelho), use `--disco DIR` ou `SISMOM_DISCO=DIR`; para ler do servidor mesmo com o disco presente, `--disco nenhum`.

Uma rodada que ainda não chegou ao disco é lida do servidor. Se um arquivo do disco não entrega os primeiros bytes em 20 s (por exemplo, num volume com arquivos em camada lenta), aquele arquivo é lido do servidor, com aviso; `SISMOM_DISCO_ESPERA` muda a espera (0 espera sempre). As pastas ficam no campo `disco` do `sources.yaml`.

## Desempenho

O volume lido depende do número de tempos e níveis pedidos, não do tamanho da área. Isso acontece porque cada bloco do arquivo guarda um passo de tempo (e um nível) do domínio inteiro. No Eta, cada passo ocupa uns 4 MB. Para pedidos grandes, use `--dry-run` antes.

Várias variáveis no mesmo comando são processadas em paralelo. O paralelismo é ajustado à máquina: variáveis em paralelo pela metade dos núcleos (até 8) e pela memória livre, conexões a 4 por núcleo e lotes de blocos que cabem em 40% da memória livre. Há sempre um teto de 32 conexões ao servidor do CPTEC. Para ver os valores escolhidos, use `sismom-subset --hardware`. Para fixá-los, use `-j`, `--concurrency` e `--mem-gb`, ou as variáveis `SISMOM_JOBS`, `SISMOM_CONCURRENCY`, `SISMOM_MEM_GB` e `SISMOM_MAX_CONNECTIONS` (o teto). Os blocos são baixados em lotes, e o lote seguinte é baixado enquanto o anterior é descomprimido. Trechos que falham por queda de conexão são pedidos de novo.

Recortes maiores que a memória funcionam: o NetCDF é gravado à medida que os blocos chegam, as conversões leem um tempo e nível por vez, e as imagens (`tif`, `cog`, `png`, `pnggeo`, `asc`, `xml`) de recortes grandes são geradas por blocos de tempo enquanto o resto baixa. Antes de baixar, o script confere se o resultado cabe no disco.

Listagens, metadados e a posição dos blocos ficam em cache em `~/.cache/sismom_subset` (ou `$SISMOM_CACHE`), validados pelo `ETag` de cada arquivo. Com o cache, repetir um recorte de 4 variáveis do Eta caiu de 61 s para 8,5 s, e o `--list-vars -l` caiu de 9,5 s para 0,6 s. Um recorte 3D do MOM caiu de 481 s (8 min), quase todo lendo o índice de blocos, para 7 s.

## Limitações

O script só lê NetCDF4/HDF5. As rodadas antigas com outro formato (por exemplo, `2026083100`, que tem arquivos GrADS e pastas 2D/3D) não seguem o padrão de nomes e não aparecem na lista.

## Conversão de formatos

A conversão está embutida no `sismom-subset`: com `-f`, a saída já sai no formato pedido (sem `nc` na lista, o NetCDF intermediário nem aparece na pasta). Com uma variável, a extensão do `-o` (`.tif`, `.csv`, `.ctl`...) já escolhe o formato. Formatos: `grads` (.ctl + .bin), `bin` (binário bruto + .json), `tif` (GeoTIFF), `cog` (Cloud Optimized GeoTIFF), `asc` (Esri ASCII Grid + `.aux.xml`), `txt` (ASCII com cabeçalho completo da grade), `csv` (grade em linhas `#` no cabeçalho; `--csv-sem-cabecalho` desliga), `geojson` (com `bbox`, `crs` e descrição da grade), `xml` (metadados ISO 19139), `wms`, `png` (mapa com título, escala de cores das figuras operacionais do SisMOM, costa, países e estados) e `pnggeo` (PNG georreferenciado com `.pgw`/`.prj` para GIS e mapas web).

`tif`, `cog`, `asc`, `xml`, `wms`, `png` e `pnggeo` geram **uma imagem por tempo e nível** (`..._2026121600_850.tif`).

O formato `wms` gera uma pasta pronta para publicar como WMS com as dimensões `TIME` e `ELEVATION`. A pasta traz os COGs, um XML ISO 19139 por imagem, o mapfile do MapServer (com uma camada por nível para clientes sem `ELEVATION`) e a configuração de ImageMosaic, o SLD e o script `publicar_geoserver.sh` do GeoServer. O pacote foi testado no MapServer 8.0.1 e no GeoServer 2.26.2.

O `sismom-convert` (ou `python sismom_convert.py`, sem instalar) faz a mesma conversão sobre NetCDF que já existem. Como biblioteca: `from netcdf_subset_tools import convert`.

```bash
# direto no recorte (sem "nc" na lista, o .nc intermediário é apagado)
sismom-subset -s eta --var tas --bbox -48 -25 -44 -21 --start 2026-12-15 --end 2026-12-16 -f grads tif

# pacote WMS (MapServer/GeoServer) com 2 níveis e 3 dias
sismom-subset -s besm-atmos --var ta:day --levels 850 200 --bbox -80 -40 -30 10 \
    --start 2026-12-16 --end 2026-12-18 -f wms -o web/

# sozinho, sobre qualquer NetCDF lat/lon
sismom-convert recorte.nc --to cog xml -o saida/
```

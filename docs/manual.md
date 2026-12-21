---
title: "sismom-subset — Manual de uso"
subtitle: "Recorte por área, período e nível dos NetCDF do SisMOM (CPTEC/INPE)"
date: "Dezembro de 2026 · versão 1.21"
lang: pt-BR
---

# Visão geral

O `sismom-subset` (script `sismom_subset.py`, do pacote `netcdf-subset-tools`) é um programa em Python, de linha de comando, que baixa **recortes** dos arquivos NetCDF de previsão do SisMOM publicados em
<https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/>.

Você escolhe:

- **a fonte** (o modelo): Eta regional, BESM atmosfera, BESM oceano ou MOM regional;
- **a rodada** (a data de inicialização), por exemplo `2026121500`;
- **a variável** (`tas`, `pr`, `ta`, `thetao`...) e, quando houver mais de uma, a tabela (`1hr`, `day`, `6hrPlev`...);
- **a área** (caixa de lat/lon ou um ponto), **o período** e **os níveis**.

O script não baixa o arquivo inteiro, que pode ter de 3 a 13 GB. Ele lê só os blocos necessários via HTTP Range e grava um NetCDF4 pequeno, com as coordenadas, os atributos CF, o `_FillValue` e o `time_bnds` do original. Com `-f`, o recorte já sai convertido para GrADS, binário, GeoTIFF, Cloud Optimized GeoTIFF, ASCII, CSV, GeoJSON, metadados ISO 19139, um pacote pronto para WMS (MapServer e GeoServer) ou mapas PNG.

Várias variáveis são baixadas em paralelo, com o paralelismo ajustado automaticamente à máquina (núcleos e memória livre), e os metadados de cada arquivo ficam num cache local. Por isso, a segunda chamada sobre os mesmos arquivos é bem mais rápida (veja [Desempenho](#desempenho-e-boas-práticas)).

As fontes ficam cadastradas no arquivo **`sources.yaml`**, que vem com o pacote. Para incluir um modelo novo, não é preciso mexer no código.

::: dica
**Atalho:** rode `sismom-subset` sem argumentos para abrir o **modo interativo**, que pergunta a fonte, a rodada, a variável, a área, o período e os níveis.
:::

# Instalação

## Requisitos

- Python 3.10 ou mais novo
- Acesso HTTPS a `ftp.cptec.inpe.br`

## Com o pip (recomendado)

O pacote `netcdf-subset-tools` instala as dependências e cria dois comandos: **`sismom-subset`** (recorte) e **`sismom-convert`** (conversão de NetCDF que já existem). Direto do GitHub:

```bash
pip install "netcdf-subset-tools[all] @ git+https://github.com/JorgeLGomes/netcdf-subset-tools"
```

Os extras entre colchetes são opcionais:

| Extra | Instala | Para |
|---|---|---|
| `[gis]` | `rasterio` | GeoTIFF, COG, XML e WMS |
| `[mapas]` | `matplotlib` | mapas PNG (`png` e `pnggeo`) |
| `[all]` | os dois | todos os formatos |

Sem extras, só com os formatos que não dependem deles (`nc`, `grads`, `bin`, `asc`, `txt`, `csv`, `geojson`):

```bash
pip install git+https://github.com/JorgeLGomes/netcdf-subset-tools
```

Outras formas:

```bash
# a versão estável mais recente (tag stable, recomendada)
pip install "netcdf-subset-tools[all] @ git+https://github.com/JorgeLGomes/netcdf-subset-tools@stable"
# uma versão específica (tag do GitHub)
pip install "netcdf-subset-tools[all] @ git+https://github.com/JorgeLGomes/netcdf-subset-tools@v1.21"
# o .whl anexado à release no GitHub
pip install "netcdf_subset_tools-1.21-py3-none-any.whl[all]"
# a partir de um clone do repositório (-e para editar o código)
pip install -e ".[all]"
```

Depois de instalar, os comandos ficam disponíveis em qualquer pasta:

```bash
sismom-subset --version                  # versão instalada (o mesmo em sismom-convert)
sismom-subset --list-sources
sismom-subset -s eta -r 2026121500 --var tas --bbox -48 -25 -44 -21 -o saida/
sismom-convert recorte.nc --to grads tif
python -m netcdf_subset_tools --help     # o mesmo que sismom-subset
```

::: nota
**Neste manual**, os exemplos usam os comandos instalados pelo pip, `sismom-subset` e `sismom-convert`. Para rodar sem instalar, na pasta do repositório, troque por `python sismom_subset.py` e `python sismom_convert.py` (ou `python -m netcdf_subset_tools`): as opções são as mesmas.
:::

## Sem instalar

Instale só as dependências e rode os scripts da pasta do repositório:

```bash
pip install numpy pandas xarray h5py netCDF4 fsspec aiohttp pyyaml
pip install rasterio   # opcional: GeoTIFF, COG, XML e WMS
pip install matplotlib # opcional: mapas PNG (png e pnggeo)
```

Com conda/mamba:

```bash
mamba install -c conda-forge numpy pandas xarray h5py netcdf4 fsspec aiohttp pyyaml rasterio matplotlib
```

## Arquivos

Para rodar sem instalar, use a pasta do repositório inteira (ou o zip da release), mantendo esta estrutura:

| Arquivo | Para que serve |
|---|---|
| `sismom_subset.py` | atalho para o recorte (`python sismom_subset.py ...`) |
| `sismom_convert.py` | atalho para converter NetCDF que já existem (a conversão do recorte já está embutida no `sismom_subset.py`) |
| `netcdf_subset_tools/` | o código (`subset.py`, `converter.py`), o cadastro das fontes (`sources.yaml`) e os contornos dos mapas (`contornos.json.gz`: costa, fronteiras e estados do Brasil, Natural Earth 1:50 m, domínio público; sem ele, os mapas saem sem contornos) |
| `exemplos.sh` / `exemplos.bat` | opcional: roteiro com 21 exemplos de extração e conversão, para Linux/macOS e Windows (ver [Roteiro de exemplos](#roteiro-de-exemplos-de-extração-e-conversão)) |

Para acrescentar fontes (por exemplo, um modelo a mais), escreva um YAML só com elas e indique o caminho com `--sources caminho/minhas_fontes.yaml` ou com a variável de ambiente `SISMOM_SOURCES`. Desde a versão 1.17, esse arquivo **se soma** ao `sources.yaml` do pacote (veja [Cadastrando fontes](#cadastrando-fontes-no-sources.yaml)). Isso vale também para o pacote instalado via pip.

## Uso interno no INPE: leitura direta do disco

Nas máquinas do INPE, os arquivos do servidor já estão num disco compartilhado, com a mesma árvore de pastas: `/pesq/dados/sismom/SisMOM/sismom_forecast` no cluster e `/dados/sismom/SisMOM/sismom_forecast` nas outras servidoras. Quando uma dessas pastas existe, o `sismom-subset` lê dali as rodadas, as listagens e os blocos de cada arquivo, sem passar pela rede e sem precisar de proxy. Os comandos são os mesmos; a primeira linha do log diz de onde a rodada está sendo lida:

```
fonte eta, rodada 2026122100 (disco /pesq/dados/sismom/SisMOM/sismom_forecast/2026122100/regional/eta/)
```

| Opção ou variável | Efeito |
|---|---|
| `--disco DIR` ou `SISMOM_DISCO=DIR` | lê de outra pasta com a mesma árvore (outra montagem ou um espelho) |
| `--disco nenhum` | lê do servidor, mesmo com o disco presente |
| `SISMOM_DISCO_ESPERA=S` | segundos à espera dos primeiros bytes de um arquivo do disco antes de lê-lo do servidor (padrão 20; 0 espera sempre) |

Uma rodada que ainda não chegou ao disco é lida do servidor. Com o disco presente, `--list-runs` e `--run latest` mostram as rodadas do disco. As pastas ficam no campo `disco` do `sources.yaml`; uma fonte cadastrada pelo usuário com outro `base_url` só usa disco se tiver o seu próprio campo `disco`.

::: nota
**Proxy:** o script respeita as variáveis `HTTPS_PROXY`/`HTTP_PROXY` do ambiente. Na rede do INPE com proxy, basta defini-las antes de rodar.
:::

# Início rápido

```bash
# 1. Quais fontes existem?
sismom-subset --list-sources

# 2. Quais variáveis tem a rodada de 15/12/2026 do Eta?
sismom-subset -s eta -r 2026121500 --list-vars

# 3. Temperatura a 2 m sobre a região de SP, primeiras 24 h
sismom-subset -s eta -r 2026121500 --var tas \
    --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-16T00
```

O arquivo é gravado na pasta atual, com um nome que descreve o recorte:

```text
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600.nc
```

# Fontes cadastradas

| Fonte | Modelo e domínio | Grade | Tabelas |
|---|---|---|---|
| `eta` | Eta 4.4.1 regional, atmosfera (América do Sul) | 0,1° regular (1806 × 1061) | `1hr`, `6hrPlevPt`, `fx` |
| `besm-atmos` | BESM 3.0 global, atmosfera | ~1,9° (192 × 96) | `6hrPlev`, `6hrPlevPt`, `day`, `fx` |
| `besm-ocean` | BESM 3.0 global, oceano e gelo marinho (MOM6) | 1° (360 × 312) | `Oday`, `SIday`, `Ofx` |
| `mom-regional` | MOM6 regional, Atlântico Sul tropical | 1/28° (571 × 857) | `Ohr`, `Oday`, `Ofx` |

As tabelas seguem o padrão CMIP: `1hr` é horária, `6hrPlev` é a cada 6 h, `6hrPlevPt` é a cada 6 h em níveis de pressão, `day`/`Oday`/`SIday` são diárias e `fx`/`Ofx` são campos fixos (orografia, máscara terra-mar, batimetria).

```text
$ sismom-subset --list-sources
eta            Eta 4.4.1 regional, atmosfera, 10 km (grade regular 0,1°), forçado pelo BESM
               https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/{run}/regional/eta/
besm-atmos     BESM 3.0 global, atmosfera (TQ062, ~1,9°), tabelas 6hrPlev/6hrPlevPt/day/fx
               https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/{run}/global/atmos/
besm-ocean     BESM 3.0 global, oceano e gelo marinho (MOM6, 1°/0,5°), tabelas Oday/SIday/Ofx
               https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/{run}/global/ocean/
mom-regional   MOM6 regional, oceano do Atlântico Sul tropical (1/28°), tabelas Ohr/Oday/Ofx
               https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/{run}/regional/mom/
```

# Explorando os dados

Antes de recortar, use os comandos de listagem para saber o que existe.

## Rodadas disponíveis: `--list-runs`

```text
$ sismom-subset -s eta --list-runs
2026083100
2026112800
...
2026121600
2026121700
```

A rodada pode ser informada como `2026121500`, `20261215` (assume 00 UTC), `2026-12-15` ou `latest`. O padrão é `latest`, que pega a rodada mais recente **que já tem arquivos publicados** para aquela fonte.

## Variáveis de uma rodada: `--list-vars`

```text
$ sismom-subset -s besm-atmos -r 2026121500 --list-vars
amdl:6hrPlev                31K  amdl_6hrPlev_BESM-3p0_dcppB-forecast_s2026121500-...
amdl:day                   165K  amdl_day_BESM-3p0_dcppB-forecast_s2026121500-...
clt:6hrPlev                 77K  clt_6hrPlev_BESM-3p0_dcppB-forecast_s2026121500-...
...
```

Cada linha mostra `variável:tabela`, o tamanho do arquivo no servidor e o nome do arquivo.

Com **`-l` / `--long-names`**, o nome do arquivo é trocado pelo **nome longo** e pela unidade da variável, lidos do cabeçalho de cada arquivo. Isso leva alguns segundos a mais:

```text
$ sismom-subset -s mom-regional -r 2026121500 --list-vars -l
(lendo os nomes longos de 16 arquivos...)
coriolis:Ofx               ...  Coriolis parameter at corner (Bu) points [s-1]
deptho:Ofx                 ...  Sea Floor Depth [m]
so:Ohr                     ...  Sea Water Salinity [psu]
thetao:Ohr                 ...  Sea Water Potential Temperature [degC]
tos:Ohr                    ...  Sea Surface Temperature [degC]
zos:Ohr                    ...  Sea surface height above geoid [m]
...
```

O nome longo e a unidade aparecem exatamente como estão nos arquivos. Em algumas variáveis do Eta e do BESM o atributo `units` está vazio, e nesse caso só o nome aparece.

## Detalhes de uma variável: `--info`

Mostra as dimensões, o domínio, o período, os níveis e o tamanho dos blocos:

```text
$ sismom-subset -s eta -r 2026121500 --var ta --info -q
ta:6hrPlevPt  Temperature  (ta_6hrPlevPt_ETA-4p4p1_dcppB-forecast_s2026121500-...)
  dims: {'time': 121, 'lev': 22, 'lat': 1061, 'lon': 1806}  chunks: (1, 1, 1061, 1806)
  lat (lat): -66.494 a 39.506
  lon (lon): -135.348 a 45.152
  tempo: 2026-12-15 00:00:00 a 2027-01-14 00:00:00 (121 passos)
  níveis (lev, hPa): 1020 1000 950 925 900 850 800 750 700 650 600 550 500 450 400
                     350 300 250 200 150 100 50
```

## Níveis de todos os arquivos: `--list-levels`

Lê só o cabeçalho de cada arquivo da rodada e agrupa as variáveis pela coordenada vertical:

```text
$ sismom-subset -s besm-atmos -r 2026121500 --list-levels
# níveis verticais — fonte besm-atmos, rodada 2026121500

lev (hPa), 18 níveis:
  1000 925 850 775 700 500 400 300 250 200 150 100 70 50 30 20 10 3
  variáveis: cvlh:6hrPlevPt, cvlh:day, ..., zg:6hrPlevPt, zg:day
```

Níveis de cada fonte na rodada 2026121500, conferidos nos arquivos:

| Fonte | Coordenada | Níveis |
|---|---|---|
| `eta` | `lev` (hPa), 22 níveis | 1020, 1000, 950, 925, 900, 850, 800, 750, 700, 650, 600, 550, 500, 450, 400, 350, 300, 250, 200, 150, 100, 50 |
| `besm-atmos` | `lev` (hPa), 18 níveis | 1000, 925, 850, 775, 700, 500, 400, 300, 250, 200, 150, 100, 70, 50, 30, 20, 10, 3 |
| `besm-ocean` | `z_l` (m), 50 níveis | 5 a 215 de 10 em 10 m, depois 225,14 ... 5316,57 |
| `besm-ocean` | `ct` (m), 5 valores | 1e-10, 0,1, 0,3, 0,7, 1,1 (categorias de espessura do gelo, só em `cn:SIday`) |
| `mom-regional` | `z_l` (m), 75 níveis | 1, 3, 5, 7, 9,005, 11,015 ... 6375 |

A lista completa, com todos os valores e as variáveis de cada grupo, está no documento **"Níveis verticais dos arquivos do SisMOM"**.

## Variável em mais de uma tabela

No BESM, a mesma variável aparece em mais de uma frequência. Nesse caso, o script pede que você escolha a tabela:

```text
$ sismom-subset -s besm-atmos -r 2026121500 --var tas
erro: 'tas' existe em mais de uma tabela (6hrPlev, day); use --var tas:6hrPlev ou --table
```

Há duas formas de escolher:

- `--var tas:day` escolhe a tabela de cada variável;
- `--table day` vale para todas as variáveis do comando.

# Fazendo recortes

## Área

| Opção | Exemplo | Significado |
|---|---|---|
| `--bbox LON_MIN LAT_MIN LON_MAX LAT_MAX` | `--bbox -48 -25 -44 -21` | caixa (ordem: oeste, sul, leste, norte) |
| `--lat MIN MAX` e `--lon MIN MAX` | `--lat -25 -21 --lon -48 -44` | a mesma caixa, com os limites separados |
| `--point LON LAT` | `--point -46.63 -23.55` | série no ponto de grade mais próximo |

- A longitude pode ser dada em **−180..180** ou **0..360**. O script converte para a convenção de cada arquivo (o BESM atmosfera usa 0..360 e o oceano global usa −280..80).
- Caixas que **cruzam a linha de data** funcionam, por exemplo `--bbox 170 -10 -170 10`.
- Se a caixa for menor que a resolução da grade, o script devolve o ponto de grade mais próximo.
- Sem nenhuma opção de área, o recorte cobre o domínio inteiro.

## Período

| Opção | Formatos aceitos | Observação |
|---|---|---|
| `--start` | `2026-12-15T06`, `2026-12-15 06:00`, `2026121506`, `2026-12-15` | início em UTC, inclusivo |
| `--end` | os mesmos | fim em UTC, inclusivo |
| `--step N` | inteiro | pega 1 a cada N passos de tempo (por exemplo, `--step 3` em dados horários dá 3 em 3 h) |

## Níveis verticais

| Opção | Exemplo | Uso |
|---|---|---|
| `--levels` | `--levels 850 500 200` | níveis exatos: hPa na atmosfera, metros no oceano |
| `--level-range MIN MAX` | `--level-range 0 100` | todos os níveis no intervalo (útil para profundidade) |

Para ver quais níveis existem, use `--info` (uma variável) ou `--list-levels` (todos os arquivos da rodada). Em `--levels`, o valor pode diferir em até 0,01 do valor do arquivo, então `--levels 9` não encontra o nível 9,005 m do MOM, mas `--levels 9.005` ou `--levels 9.01` encontram.

## Saída

| Opção | Comportamento |
|---|---|
| `-o pasta/` (padrão: `.`) | grava um arquivo por variável e formato, com nome automático, em `pasta/<rodada>/<formato>/` (veja abaixo) |
| `--flat` | grava tudo direto em `pasta/`, sem as subpastas de rodada e formato (como até a versão 1.13) |
| `-o arquivo.nc` | nome exato (só quando o comando tem uma variável) |
| `-o arquivo.tif` / `.ctl` / `.csv` / `.geojson` ... | com uma variável, a extensão do `-o` já escolhe o formato de saída |
| `-f` / `--format nc grads bin tif cog asc txt csv geojson xml wms png pnggeo` | um ou mais formatos (padrão `nc`). Sem `nc` na lista, o NetCDF intermediário é apagado e só ficam os formatos pedidos. `tif`, `cog`, `asc`, `xml`, `wms`, `png` e `pnggeo` geram **uma imagem por tempo e nível** |
| `--undef VALOR` | valor de dado ausente nos formatos binário e GIS |
| `--csv-sem-cabecalho` | grava o CSV sem as linhas `#` de grade, só com a linha de colunas |
| `--complevel 0-9` | compressão zlib do NetCDF de saída (padrão 4) |

O nome automático segue o padrão
`fonte_variável_tabela_rodada_latS_N_lonW_E_início-fim.nc`; os outros formatos usam o mesmo nome com a extensão deles (veja [Conversão de formatos](#conversão-de-formatos-binário-e-gis)).

Desde a versão 1.14, a saída de `-o pasta/` é organizada por **data da condição inicial (rodada)** e por **formato**:

```text
saida/
└── 2026121800/          rodada (AAAAMMDDHH da condição inicial)
    ├── nc/              eta_ta_6hrPlevPt_2026121800_....nc
    ├── grads/           .ctl + .bin
    ├── cog/             um _cog.tif por tempo e nível
    ├── png/             um mapa por tempo e nível
    └── csv/ ...         uma subpasta para cada formato pedido com -f
```

As subpastas têm o nome do formato (`nc`, `grads`, `bin`, `tif`, `cog`, `asc`, `txt`, `csv`, `geojson`, `xml`, `wms`, `png`, `pnggeo`) e só são criadas para os formatos pedidos. Rodadas diferentes ficam em pastas diferentes. Para separar também as fontes, indique-as no `-o` (`-o saida/eta`, `-o saida/besm`), como no [roteiro de exemplos](#roteiro-de-exemplos-de-extração-e-conversão). Com `-o arquivo.tif` (uma variável), o nome e o lugar são exatamente os indicados, sem subpastas.

## Acumulados em janelas: `--acumular`

Desde a versão 1.15, o recorte pode sair **somado em janelas de tempo**, como a precipitação acumulada em 24 h. O usuário escolhe a duração da janela, o início da primeira e de quanto em quanto tempo uma nova janela começa:

| Opção | Exemplo | Uso |
|---|---|---|
| `--acumular DURAÇÃO` | `24h`, `6h`, `3d`, `30min` | duração de cada janela |
| `--acum-inicio DATA` | `2026-12-15T12` | início da primeira janela (padrão: `--start` ou, sem ele, a condição inicial) |
| `--acum-passo DURAÇÃO` | `6h` | avanço entre os inícios (padrão: a própria duração, sem sobreposição) |
| `--acum-unidade UNIDADE` | `m`, `mm`, `"kg m-2 s-1"` | unidade dos valores, quando o arquivo não informa ou informa errado |
| `--acum-tipo` | `total`, `taxa`, `acumulado` | o que cada valor é (veja abaixo) |
| `--acum-zera DURAÇÃO` | `24h` | com `--acum-tipo acumulado`: de quanto em quanto tempo o acumulado volta a zero (a partir de 00Z) |

Com `--acumular 24h --acum-inicio 2026-12-15T12 --acum-passo 6h --end 2026-12-18`, as janelas são 15/12 12Z a 16/12 12Z, 15/12 18Z a 16/12 18Z, e assim por diante, até a última que termina em 18/12 00Z. Cada campo de saída fica no **fim** da sua janela, e o NetCDF traz `time_bnds` com início e fim. Só entram janelas cobertas inteiras pelos dados. As janelas precisam começar e terminar nos limites dos registros: com dados de 6 em 6 h, uma janela que começa às 03Z é recusada.

A soma é feita em fluxo. Cada tempo é baixado e lido uma vez só, mesmo com janelas que se sobrepõem, e a memória usada é a de um campo 2D por nível para cada janela aberta. O custo de download é o de um recorte comum do mesmo período.

**O que cada valor representa.** Para somar certo, o script precisa saber se cada valor é o total no intervalo do registro (`total`), uma taxa média no intervalo (`taxa`, multiplicada pela duração do intervalo) ou um acumulado que cresce até zerar (`acumulado`, do qual se tiram as diferenças). Isso vem da unidade do arquivo (`kg m-2 s-1` é taxa; `m`, `mm` e `kg m-2` são totais) ou, quando o arquivo não traz unidade, do bloco `acumulacao` da fonte no `sources.yaml` (campo `acumulacao`, veja [Cadastrando fontes](#cadastrando-fontes-no-sources.yaml)). Já cadastrados:

| Fonte | Variáveis | Valores | Intervalo |
|---|---|---|---|
| `eta` | `pr`, `prc`, `prge`, `prsn` (1hr) | total em metros | a hora que termina no horário do registro |
| `besm-atmos` | `pr`, `prc`, `prsn` (day) | total em mm | o dia que termina no horário do registro |
| `besm-ocean` | `pr`, `prsn`, `lprec` (Oday) | taxa em kg m⁻² s⁻¹ (informada no arquivo) | `time_bnds` do arquivo |

No Eta, cada valor é o acumulado no intervalo da própria tabela, em metros: na saída horária, a chuva da hora; numa saída de 6 em 6 h, a chuva das 6 h. O `long_name` "Total 6h Precip." do arquivo horário é herdado e não vale para ele. O intervalo de cada registro é tirado do espaçamento entre os tempos, por isso `--step` não pode ser usado com `--acumular`. Precipitação, neve e fluxos de água saem em **mm** (1 kg m⁻² = 1 mm). Para variáveis sem cadastro e sem unidade no arquivo, informe `--acum-unidade` (e `--acum-tipo`, se preciso); sem isso, o script para com uma mensagem clara em vez de somar às cegas.

Os nomes ganham `_acum24h`, e cada imagem leva no fim do nome a data de validade do acumulado, que é o fim da janela (`..._acum24h_2026121912.png`). O o resultado funciona com todos os formatos de `-f` e com as pastas por rodada:

```bash
# Eta: chuva em 24 h, nova janela a cada 6 h, a partir de 15/12 12Z: NetCDF e mapas PNG
sismom-subset -s eta -r 2026121500 --var pr --bbox -50 -25 -40 -15 \
    --acumular 24h --acum-inicio 2026-12-15T12 --acum-passo 6h --end 2026-12-18 \
    -f nc png -o saida/

# BESM atmosfera: chuva em 5 dias (pêntadas) sobre a América do Sul, em GeoTIFF
sismom-subset -s besm-atmos -r 2026121500 --var pr:day --bbox -82 -56 -34 13 \
    --acumular 5d --start 2026-12-15 --end 2027-01-14 -f tif -o saida/

# Um NetCDF já baixado (Eta, sem unidade no arquivo): acumulado de 24 h e CSV
sismom-convert eta_pr.nc --acumular 24h --acum-unidade m --to csv
```

# Exemplos

## Eta: temperatura a 2 m, de 3 em 3 horas

```text
$ sismom-subset -s eta -r 2026121500 --var tas --bbox -48 -25 -44 -21 \
      --start 2026-12-15T00 --end 2026-12-16T00 --step 3 -o saida/
fonte eta, rodada 2026121500
[eta/tas:1hr] 1 arquivo(s); lendo metadados
  recorte {'time': 9, 'lat': 40, 'lon': 40}: 36 MB a ler do servidor
  salvo em saida/2026121500/nc/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600.nc (0.06 MB, 3 s)
```

## Eta: vento e geopotencial em 850 e 500 hPa

```bash
sismom-subset -s eta --var ua va zg --levels 850 500 \
    --bbox -60 -35 -35 -10 --start 2026-12-20 --end 2026-12-22 -o saida/
```

## Eta: precipitação acumulada horária em um ponto (São Paulo)

```bash
sismom-subset -s eta -r 2026121500 --var pr \
    --point -46.63 -23.55 --start 2026-12-15 --end 2026-12-22 -o pr_sp.nc
```

## BESM atmosfera: duas variáveis diárias e níveis de pressão

```text
$ sismom-subset -s besm-atmos -r 2026121500 --var ta:day pr:day \
      --levels 850 200 --bbox -80 -40 -30 10 -o saida/
fonte besm-atmos, rodada 2026121500
[besm-atmos/ta:day] 1 arquivo(s); lendo metadados
  recorte {'time': 31, 'lev': 2, 'lat': 26, 'lon': 27}: 4 MB a ler do servidor
  salvo em saida/2026121500/nc/besm-atmos_ta_day_2026121500_lat-40_10_lon-80_-30_2026121600-2027011500.nc
[besm-atmos/pr:day] 1 arquivo(s); lendo metadados
  recorte {'time': 31, 'lat': 26, 'lon': 27}: 2 MB a ler do servidor
  salvo em saida/2026121500/nc/besm-atmos_pr_day_2026121500_lat-40_10_lon-80_-30_2026121600-2027011500.nc
```

## BESM oceano: temperatura até 100 m de profundidade

```text
$ sismom-subset -s besm-ocean -r 2026121500 --var thetao \
      --bbox -50 -30 -30 -10 --level-range 0 100 --start 2026-12-15 --end 2026-12-18 -o saida/
[besm-ocean/thetao:Oday] 1 arquivo(s); lendo metadados
  recorte {'time': 3, 'z_l': 10, 'yh': 40, 'xh': 20}: 8 MB a ler do servidor
  salvo em saida/2026121500/nc/besm-ocean_thetao_Oday_2026121500_lat-30_-10_lon-50_-30_2026121512-2026121712.nc
```

## BESM oceano: região que cruza a linha de data (Pacífico equatorial)

```bash
sismom-subset -s besm-ocean -r 2026121500 --var tos --bbox 170 -10 -170 10 -o pacifico.nc
```

## MOM regional: série horária da TSM em frente a Salvador

```text
$ sismom-subset -s mom-regional -r 2026121500 --var tos \
      --point -38.4 -13.1 --start 2026-12-15 --end 2026-12-16 -o saida/tos_salvador.nc
[mom-regional/tos:Ohr] 1 arquivo(s); lendo metadados
  recorte {'time': 24, 'yh': 1, 'xh': 1}: 20 MB a ler do servidor
  salvo em saida/tos_salvador.nc (0.03 MB, 3 s)
```

## Campos fixos (orografia, máscara, batimetria)

```bash
sismom-subset -s eta --var orog sftlf --bbox -55 -35 -35 -15 -o fixos/
sismom-subset -s mom-regional --var deptho --bbox -40 -20 -35 -15 -o fixos/
```

## Estimar antes de baixar: `--dry-run`

```text
$ sismom-subset -s eta -r 2026121500 --var tas --bbox -48 -25 -44 -21 --dry-run
[eta/tas:1hr] 1 arquivo(s); lendo metadados
  recorte {'time': 721, 'lat': 40, 'lon': 40}: 2,876 MB a ler do servidor
```

## Modo interativo

```text
$ sismom-subset

Fontes cadastradas:
  1) eta            Eta 4.4.1 regional, atmosfera, 10 km ...
  2) besm-atmos     BESM 3.0 global, atmosfera ...
  3) besm-ocean     BESM 3.0 global, oceano e gelo marinho ...
  4) mom-regional   MOM6 regional, oceano do Atlântico Sul tropical ...
Escolha a fonte (número ou nome) [1]: 2
Rodadas mais recentes: 2026121000 ... 2026121600 2026121700
Rodada (AAAAMMDDHH, AAAA-MM-DD ou latest) [latest]: 2026121500

Variáveis de besm-atmos/2026121500:
  (lendo os nomes longos de 120 arquivos...)
  amdl    6hrPlev, day       ...
  pr      6hrPlev, day       TOTAL PRECIPITATION
  ta      6hrPlevPt, day     TIME MEAN ABSOLUTE TEMPERATURE
  tas     6hrPlev, day       TIME MEAN TEMP AT 2-M FROM SFC
  ...
Variável(is), separadas por espaço (ex.: tas ou ta:day): ta orog
  'ta' existe em 6hrPlevPt, day. Qual tabela [6hrPlevPt]: day
Área lon_min lat_min lon_max lat_max (vazio = domínio todo; 2 números = ponto lon lat): -50 -25 -40 -15
Início (vazio = desde o começo): 2026-12-16
Fim (vazio = até o final): 2026-12-17
  níveis de ta:day (lev, hPa): 1000 925 850 775 700 500 400 300 250 200 150 100 70 50 30 20 10 3
  (orog:fx não tem níveis; a escolha vale só para as outras)
Níveis (ex.: 850 500, ou faixa 0-100; vazio = todos): 850 200
Pasta de saída [.]: saida
```

Por padrão, a lista de variáveis do modo interativo mostra o **nome longo** e a unidade de cada variável, com as tabelas disponíveis lado a lado. Para uma lista mais curta e rápida, só com `var:tabela`, use `sismom-subset -i --short-names`.

O modo interativo só faz as perguntas que se aplicam às variáveis escolhidas:

- **Níveis:** a pergunta só aparece se alguma variável tiver dimensão vertical. Antes dela, o script mostra os níveis disponíveis. Para variáveis de superfície, como `tos` do `mom-regional` ou `tas` do Eta, a pergunta é pulada. Você pode responder com uma lista (`850 500`) ou com uma faixa (`0-100`).
- **Período:** é pulado quando todas as variáveis são campos fixos (`fx`/`Ofx`).
- **Tabela:** se a variável existir em mais de uma tabela, o script pergunta qual usar.
- **Respostas inválidas:** uma área, data ou nível mal digitado faz o script perguntar de novo, sem encerrar.

Para forçar o modo interativo junto com outras opções, por exemplo outro YAML, use `-i`.

# Conversão de formatos (binário e GIS)

A conversão está **embutida no `sismom-subset`**: com `-f/--format`, o script já entrega o dado no formato pedido, sem depender de outro arquivo. Quando `nc` não está na lista, o NetCDF é só um passo intermediário, gravado numa pasta temporária e apagado no fim, e na pasta de saída ficam só os arquivos pedidos.

O `sismom-convert` (ou `python sismom_convert.py`, sem instalar) é opcional. Ele serve para converter NetCDF que já existem (de recortes antigos ou qualquer NetCDF CF em grade lat/lon) e usa o mesmo código do recorte.

| Formato | Arquivos gerados | Para que serve |
|---|---|---|
| `nc` | `.nc` | NetCDF4 do recorte (padrão) |
| `grads` | `.ctl` + `.bin` | binário GrADS (float32 little-endian), pronto para `open` no GrADS, no CDO e em scripts Fortran/C |
| `bin` | `_raw.bin` + `_raw.json` | binário bruto float32 na ordem C (tempo, nível, lat, lon), com as dimensões, coordenadas e o `undef` descritos no JSON |
| `tif` | `_AAAAMMDDHH[_nível].tif` | GeoTIFF em EPSG:4326, **uma imagem por tempo e nível**, com variável, tempo, nível e unidade nas tags (requer `rasterio`) |
| `cog` | `_AAAAMMDDHH[_nível]_cog.tif` | Cloud Optimized GeoTIFF (blocos internos 256 × 256, *overviews* e compressão deflate), uma imagem por tempo e nível; pode ser servido direto por HTTP para WebGIS (requer `rasterio`) |
| `asc` | `.asc` + `.prj` + `.asc.aux.xml` | Esri ASCII Grid para GIS, um arquivo por tempo/nível; variável, unidade, tempo e nível vão no `.aux.xml`, que o QGIS/GDAL lê (sem dependências extras) |
| `txt` | `.txt` | ASCII com **cabeçalho completo da grade** e todos os tempos/níveis num arquivo só (ver abaixo) |
| `csv` | `.csv` | tabela longa (`time`, nível, `lat`, `lon` e o valor), com a **descrição da grade no cabeçalho** em linhas `#` |
| `geojson` | `.geojson` | pontos de grade com os valores de cada tempo/nível nas propriedades (até 200 mil pontos); o arquivo traz `bbox`, `crs` e um membro `grid` com a descrição da grade |
| `xml` | `_AAAAMMDDHH[_nível].xml` | metadados **ISO 19115/19139** de cada imagem (título, resumo, instituição, contato, licença, extensão geográfica, tempo, nível, mínimo e máximo, arquivo de origem), com o mesmo nome das imagens `tif` |
| `wms` | pasta `_wms/` | pacote pronto para publicar como **WMS** com as dimensões `TIME` e `ELEVATION`: COGs, XML ISO 19139, mapfile do MapServer, ImageMosaic + SLD + script REST do GeoServer (ver [Publicação em WMS](#publicação-em-wms-mapserver-e-geoserver)) |
| `png` | `_AAAAMMDDHH[_nível].png` | **mapa pronto para ver ou apresentar**, um por tempo e nível: título (variável, unidade, data, nível, modelo), escala de cores, costa, países e estados do Brasil (requer `matplotlib`) |
| `pnggeo` | `_AAAAMMDDHH[_nível]_geo.png` + `.pgw` + `.prj` + `.aux.xml`, e `_legenda.png` | PNG **georreferenciado** (um pixel por ponto de grade, valor ausente transparente) para sobrepor no QGIS ou num mapa web, mais uma legenda por nível (requer `matplotlib`) |

## No recorte: `-f` / `--format`

```bash
# recorte já convertido para GrADS e GeoTIFF; sem "nc" na lista, só .ctl/.bin/.tif ficam na pasta
sismom-subset -s eta -r 2026121500 --var tas pr --bbox -48 -25 -44 -21 \
    --start 2026-12-15 --end 2026-12-16 -f grads tif -o saida/

# mantendo também o NetCDF
sismom-subset -s besm-atmos --var ta:day --levels 850 200 --bbox -80 -40 -30 10 -f nc grads csv

# com uma variável, a extensão do -o já escolhe o formato
sismom-subset -s mom-regional --var tos --point -38.4 -13.1 \
    --start 2026-12-15 --end 2026-12-16 -o tsm_salvador.csv
sismom-subset -s eta --var tas --bbox -48 -25 -44 -21 --start 2026-12-15 --end 2026-12-16 -o tas_sp.tif
```

Saída típica:

```text
[eta/tas:1hr] 1 arquivo(s); lendo metadados
  recorte {'time': 4, 'lat': 40, 'lon': 40}: 16 MB a ler do servidor
  recorte lido (3 s); convertendo para grads, tif, txt
  salvo em out/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121503.ctl
  salvo em out/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121503.bin
  salvo em out/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121503_2026121500.tif
  salvo em out/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121503_2026121501.tif
  salvo em out/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121503_2026121502.tif
  salvo em out/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121503_2026121503.tif
  salvo em out/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121503.txt
```

Extensões reconhecidas no `-o`: `.nc`, `.ctl` (GrADS), `.bin` (bruto), `.tif`, `.asc`, `.txt`, `.csv`, `.geojson`, `.png`. Com `-o tas_sp.tif`, as imagens saem como `tas_sp_2026121500.tif`, `tas_sp_2026121501.tif` etc.

**Nome das imagens.** Nos formatos de uma imagem por tempo e nível, o sufixo é o tempo em UTC (`AAAAMMDDHH`, ou `AAAAMMDDHHmm` quando há minutos, como nos dados horários do MOM às `hh:30`) seguido do nível, com `p` no lugar do ponto decimal: `_2026121600_850.tif`, `_202612150630_9p005.tif`. Campos fixos usam `_fixo`.

No modo interativo, o script pergunta os formatos depois dos níveis (o padrão é `nc`).

## Sozinho: `sismom-convert`

```bash
sismom-convert recorte.nc --to grads tif csv
sismom-convert saida/2026121500/nc/*.nc --to tif -o gis/
sismom-convert recorte.nc --to grads --undef=-9.99e8
```

| Opção | Descrição |
|---|---|
| `--to` / `-t` | um ou mais formatos: `grads bin tif cog asc txt csv geojson xml wms png pnggeo` |
| `-o` | pasta de saída (padrão: a do arquivo de entrada) |
| `--var` | variável a converter (padrão: a principal do arquivo) |
| `--undef` | valor de dado ausente (padrão: o `_FillValue` nos binários, `-9999` nos rasters e vazio no CSV) |
| `--csv-sem-cabecalho` | CSV sem as linhas `#` da grade |

## Como biblioteca

```python
from netcdf_subset_tools import convert   # pacote instalado via pip
# ou, na pasta do repositório sem instalar: from sismom_subset import convert
arquivos = convert("recorte.nc", ["grads", "tif"], out_dir="saida")
```

## Abrir no GrADS

O NetCDF (`.nc`) abre no GrADS com `sdfopen` (por exemplo, `sdfopen eta_pr_..._acum24h.nc`), e não com `open`, que espera um descritor `.ctl`. Com `-f grads`, o recorte já sai como `.ctl` + `.bin`, que abre com `open`.

## Exemplo de `.ctl` gerado

BESM, `ta` diária em 850 e 200 hPa:

```text
dset ^besm-atmos_ta_day_2026121500_lat-40_10_lon-80_-30_2026121600-2027011500.bin
* níveis (hPa): 850 200
title TIME MEAN ABSOLUTE TEMPERATURE - gerado por sismom_subset.py de ta_day_BESM-3p0_dcppB-forecast_s2026121500-r1i1p1f1_gn_20261216-20270115.nc
undef 1e+20
options little_endian
xdef 27 linear -78.750000 1.87500000
ydef 26 linear -38.237740 1.86525640
zdef 2 levels 850 200
tdef 31 linear 00:00Z16DEC2026 1dy
vars 1
ta 2 99 TIME MEAN ABSOLUTE TEMPERATURE
endvars
```

O binário é gravado com a latitude de sul para norte e a longitude de oeste para leste, então o `.ctl` não precisa de `yrev`. As grades regulares usam `linear`, as não uniformes usam `levels`, e o `zdef` sempre lista os níveis explicitamente. Campos fixos (`fx`/`Ofx`) recebem um `tdef` fictício de um passo.

## ASCII, CSV e GeoJSON com informações da grade

**`txt` (ASCII com cabeçalho completo).** Um arquivo por variável. O cabeçalho, em linhas iniciadas por `#`, descreve a grade inteira. Depois dele vem um bloco por tempo/nível, com as linhas de norte para sul. Se a grade não for regular, o cabeçalho lista todas as latitudes e longitudes, sem interpolação:

```text
# SisMOM - recorte em ASCII gerado por sismom_subset.py
# origem: tas_1hr_ETA-4p4p1_dcppB-forecast_s2026121500-r1i1p1f1_gr_2026121500-2027011400.nc
# variavel: tas
# nome_longo: Shelter Temperature
# unidade: -
# crs: EPSG:4326 (WGS 84, graus de latitude/longitude)
# grade: regular
# nx (colunas): 40
# ny (linhas): 40
# lon_min: -47.9476   lon_max: -44.0476   dx: 0.1
# lat_min: -24.99423   lat_max: -21.09423   dy: 0.1
# coordenadas: centro das células
# undef: -9999
# tempos: 9   inicio: 2026-12-15T00:00:00   fim: 2026-12-16T00:00:00   passo: 3hr
# ordem: linhas de norte para sul (1a linha = lat_max), colunas de oeste para leste
# blocos: 9, cada um com 40 linhas x 40 colunas, precedido por uma linha '# bloco ...'
# bloco 1   tempo: 2026-12-15T00:00:00
297.541 297.919 297.777 297.634 ...
```

Em Python, um bloco pode ser lido com `np.loadtxt(arquivo, comments="#", max_rows=ny, skiprows=...)`, ou o arquivo inteiro com `np.loadtxt(arquivo).reshape(-1, ny, nx)`.

**`asc` (Esri ASCII Grid).** O cabeçalho Esri (`ncols`, `nrows`, `xllcorner`, `yllcorner`, `cellsize`, `NODATA_value`) já descreve a grade. Ele não pode ter linhas extras, porque o GDAL e o QGIS deixam de abrir o arquivo (testado). Por isso, variável, nome longo, unidade, tempo e nível vão no `.asc.aux.xml` ao lado, que o QGIS mostra em *Propriedades → Informação*. O `.prj` traz o CRS.

**`csv`.** Antes da linha de colunas, o CSV traz o mesmo cabeçalho `#` do `txt`, com o arquivo de origem no servidor, variável, unidade, CRS, grade, limites, undef, tempos, níveis e a lista das colunas:

```text
# SisMOM - recorte em CSV gerado por sismom_subset.py
# origem: tos_Ohr_MOM-6_dcppB-forecast_s2026121500-r1i1p1f1_gn_2026121500-2027011323.nc
# variavel: tos
# nome_longo: Sea Surface Temperature
# unidade: degC
# crs: EPSG:4326 (WGS 84, graus de latitude/longitude)
# grade: regular
# nx (colunas): 1
# ny (linhas): 1
# lon_min: -38.388792   lon_max: -38.388792   dx: - (1 ponto)
# lat_min: -13.109685   lat_max: -13.109685   dy: - (1 ponto)
# coordenadas: centro das células
# undef: vazio
# tempos: 3   inicio: 2026-12-15T00:30:00   fim: 2026-12-15T02:30:00   passo: 1hr
# linhas de dados: 3 (uma por tempo/ponto de grade)
# colunas: time, lat, lon, tos
# leitura: pandas.read_csv(arquivo, comment='#')
time,lat,lon,tos
2026-12-15T00:30:00,-13.1097,-38.3888,27.955
2026-12-15T01:30:00,-13.1097,-38.3888,27.9085
2026-12-15T02:30:00,-13.1097,-38.3888,27.877
```

Para ler o arquivo, use `pandas.read_csv(arquivo, comment="#")` em Python ou `read.csv(arquivo, comment.char = "#")` em R. Para importar no QGIS ou no Excel, que não ignoram linhas `#`, gere o CSV sem o cabeçalho com `--csv-sem-cabecalho`, ou use a opção do QGIS que descarta as primeiras linhas.

**`geojson`.** Além dos pontos, o arquivo tem `bbox`, `crs` (CRS84) e um membro `grid` com variável, unidade, `nx`, `ny`, limites, `dx`, `dy`, tempos, níveis e a lista das chaves de cada valor:

```json
"grid": {"variavel": "tas", "nome_longo": "Shelter Temperature", "nx": 40, "ny": 40,
         "lon_min": -47.9476, "lon_max": -44.0476, "lat_min": -24.99423, "lat_max": -21.09423,
         "dx": 0.1, "dy": 0.1, "grade_regular": true,
         "tempos": {"n": 9, "inicio": "2026-12-15T00:00:00", "fim": "2026-12-16T00:00:00", "passo": "3hr"},
         "chaves": ["2026121500", "2026121503", ...]}
```

## Publicação em WMS (MapServer e GeoServer)

Com `-f wms`, cada variável ganha uma pasta `..._wms/` pronta para virar uma camada WMS com **dimensão de tempo (`TIME`) e de nível (`ELEVATION`)**. O WMS é um serviço, não um formato de arquivo. Por isso o script entrega as imagens e a configuração dos dois servidores mais usados, e o servidor faz o resto.

```bash
sismom-subset -s besm-atmos -r 2026121500 --var ta:day --levels 850 200 \
    --bbox -80 -40 -30 10 --start 2026-12-16 --end 2026-12-18 -f wms -o web/
```

```text
besm-atmos_ta_day_..._wms/
  LEIAME.txt                     instruções e URLs de exemplo
  CAMADA.map                     mapfile do MapServer
  indice_CAMADA.geojson          índice das imagens (tempo, nível, caminho)
  CAMADA.sld                     estilo (rampa viridis) para o GeoServer
  publicar_geoserver.sh          publica no GeoServer pela API REST
  imagens/
    ta_t2026121600_z850.tif      COG, um por tempo e nível
    ta_t2026121600_z200.tif
    ...
    indexer.properties           configuração do ImageMosaic
    timeregex.properties         tempo lido do nome (_tAAAAMMDDHH)
    elevationregex.properties    nível lido do nome (_zNÍVEL)
  metadados/
    ta_t2026121600_z850.xml      ISO 19139 de cada imagem
    ...
```

`CAMADA` é o nome da camada, no formato `fonte_variável_tabela_rodada` (ex.: `besm_atmos_ta_day_2026121500`). A escala de cores vai do mínimo ao máximo do recorte, e o valor ausente fica transparente.

**MapServer.** Copie a pasta para o servidor e aponte o `mapserv` para o `.map`:

```text
http://SEU_SERVIDOR/cgi-bin/mapserv?map=/caminho/besm_atmos_ta_day_2026121500.map
    &SERVICE=WMS&REQUEST=GetCapabilities
...&REQUEST=GetMap&LAYERS=besm_atmos_ta_day_2026121500&TIME=2026-12-17T00:00:00Z&ELEVATION=200&...
```

A camada principal tem as dimensões `time` e `elevation`. O MapServer aplica o tempo padrão quando o `TIME` não é enviado, mas não aplica o nível padrão. Por isso o mapfile também traz um grupo com **uma camada por nível** (`..._850`, `..._200`), só com a dimensão de tempo, para clientes que não enviam `ELEVATION`, como o QGIS. No MapServer 8, o `mapserver.conf` precisa liberar o caminho do mapfile (`MS_MAP_PATTERN`).

**GeoServer.** Rode o script na máquina do GeoServer (ou numa pasta que ele enxergue):

```bash
GEOSERVER=http://localhost:8080/geoserver USUARIO=admin SENHA=... ./publicar_geoserver.sh
```

O script cria o workspace `sismom` (mude com `WORKSPACE=...`), publica a pasta `imagens/` como ImageMosaic, liga as dimensões de tempo e nível e aplica o estilo SLD. O índice do mosaico é gravado em GeoPackage, porque o índice padrão em shapefile guarda só a data, sem a hora, e juntaria os horários do mesmo dia. O nível padrão é o mais próximo da superfície: a maior pressão na atmosfera e a menor profundidade no oceano. Recomenda-se iniciar o GeoServer com `-Duser.timezone=GMT`.

```text
http://SEU_GEOSERVER/geoserver/sismom/wms?SERVICE=WMS&REQUEST=GetMap
    &LAYERS=sismom:besm_atmos_ta_day_2026121500&TIME=2026-12-17T00:00:00Z&ELEVATION=200&...
```

## Metadados XML (ISO 19139)

O formato `xml`, e a pasta `metadados/` do pacote `wms`, trazem um arquivo ISO 19115/19139 por imagem, que pode ser importado em catálogos como o GeoNetwork. Cada arquivo descreve o título (variável, tempo e nível), um resumo com o modelo, o experimento e o membro, a instituição e o contato do arquivo original, a licença e as palavras-chave. Também descreve o CRS (EPSG:4326), a grade (colunas, linhas e resolução), a extensão geográfica, o instante de tempo, o nível vertical, o mínimo e o máximo da imagem e o endereço do arquivo de origem no servidor.

## Mapas PNG

O formato `png` gera um mapa por tempo e nível, pronto para relatórios e apresentações:

- **título** com o nome longo e a unidade, a data/hora em UTC, o nível e o modelo;
- **escala de cores das figuras operacionais do SisMOM** (as publicadas em `sismom_fig/sismom_oper` no FTP do CPTEC), com os mesmos níveis, as mesmas cores e as mesmas unidades, para as variáveis que têm figura operacional (tabela abaixo);
- para as outras variáveis, **escala automática** pelo tipo de variável (tons de azul a partir de zero para chuva, azul-vermelho para temperatura, divergente centrada em zero para vento e `viridis` para o resto), **igual para todos os tempos de um mesmo nível** (percentis 2 a 98), para que a sequência de mapas possa ser comparada. Nessas, o valor ausente (por exemplo, terra numa variável de oceano) aparece em cinza;
- **costa, países e estados do Brasil** (Natural Earth 1:50 m, no arquivo `contornos.json.gz` ao lado do script), inclusive em caixas que cruzam a linha de data;
- a grade original é desenhada sem interpolação, inclusive a gaussiana do BESM.

O `pnggeo` serve para outro uso: é uma imagem "crua", com um pixel por ponto de grade e o norte em cima, acompanhada do *world file* `.pgw`, do `.prj` e de um `.aux.xml` com o CRS. O QGIS e o GDAL a abrem já posicionada em EPSG:4326. Num mapa web, ela pode ser usada como *image overlay* (por exemplo, `L.imageOverlay` no Leaflet) com os limites do `.pgw`. A `_legenda.png` de cada nível traz a escala de cores.

Num recorte de um ponto só (`--point`), não há mapa a desenhar: use `csv` ou `txt`.

### Escalas das figuras operacionais

Desde a versão 1.16, os `png` e `pnggeo` usam as escalas de cores das figuras operacionais do SisMOM. Os níveis e as cores foram tirados das barras de cores dessas figuras, e os mapas são convertidos para as unidades delas (só na imagem: os outros formatos guardam os valores do arquivo). Abaixo do primeiro nível e acima do último valem as cores dos triângulos da barra.

| Fonte | Variável | Unidade no mapa | Níveis |
|---|---|---|---|
| `eta` | `pr` (1hr) | mm/h (m × 1000) | 0,2, 1 a 14 |
| qualquer | `pr` acumulado (`--acumular`) | mm | 1, 2, 4 ... 100, 150 (a escala da precipitação de 24 h do Eta) |
| `eta` | `psl` | hPa | 980 a 1036, de 4 em 4 |
| `eta` | `tas` | °C (K − 273,15) | −8 a 40, de 2 em 2 |
| `eta` | `sfcWind` | m/s | 0 a 20, de 2 em 2 |
| `besm-atmos` | `huss` (day) | g/kg (kg/kg × 1000) | 1 a 16, 18 a 28 |
| `besm-atmos` | `pr` (day) | mm/dia | 0,5, 1, 2 a 42 |
| `besm-atmos` | `tas` (day) | °C | −8 a 34, de 2 em 2 |
| `besm-ocean`, `mom-regional` | `so`, `sos` | psu | 30 a 40, de 0,5 em 0,5 |
| `besm-ocean` | `thetao`, `tos` | °C | −5 a 33, de 1 em 1 |
| `mom-regional` | `thetao`, `tos` | °C | 17 a 29, de 0,5 em 0,5 |
| `besm-ocean` | `pr` (Oday) | mm/dia (kg m⁻² s⁻¹ × 86400) | a mesma do `pr` do BESM atmosfera |

As figuras de vento e corrente do SisMOM (`uvas`, `uva850`, `uvo`) são de velocidade, com vetores ou linhas de corrente; as componentes `ua`, `va`, `uo` e `vo` dos recortes continuam com a escala automática, divergente. As escalas ficam em `netcdf_subset_tools/paletas.py`, que também traz as de vento a 10 m do BESM, saldo de radiação, vento em 850 hPa e velocidade da corrente, prontas para quando essas variáveis forem recortadas.

`--paleta auto` (no `sismom-subset` e no `sismom-convert`) volta à escala automática, ajustada aos valores do recorte, o que pode ser melhor para ver detalhes de uma área pequena.

Por padrão, o PNG pinta uma caixa com o valor de cada ponto de grade, e numa área pequena os pontos aparecem como quadrados. Com `--interpolar` (no `sismom-subset` e no `sismom-convert`), o mapa sai em contornos preenchidos, interpolados linearmente entre os pontos, como o shaded do GrADS, com as mesmas faixas da escala (a operacional ou, com `--paleta auto`, 20 faixas de valores redondos). O mapa termina no último ponto de grade, meia célula antes da borda das caixas. O `pnggeo` continua com um pixel por ponto de grade, para os GIS.

```bash
sismom-subset --source eta --var tas --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-16T00 -f png --interpolar
```

## Detalhes e limitações

- **Grade regular nos rasters:** GeoTIFF e ASCII Grid exigem espaçamento constante. Quando a latitude não é uniforme, como na grade gaussiana do BESM atmosfera em áreas grandes ou na grade do oceano global, o script interpola linearmente só na latitude e avisa. Os formatos `nc`, `grads`, `bin`, `csv` e `geojson` mantêm a grade original.
- **Longitude:** nos formatos GIS, grades em 0..360 são convertidas para −180..180.
- **Orientação:** GeoTIFF e ASCII Grid são gravados com o norte em cima (padrão GIS). O GrADS e o binário bruto usam a ordem sul para norte.
- **Pontos isolados** (`--point`): use `csv` ou `geojson`. Um raster de 1 × 1 pixel não tem resolução definida.
- **GeoTIFF, COG, XML e WMS** requerem `pip install rasterio`. Sem ele, use `asc`, que não tem dependências extras.
- **Imagens por tempo e nível:** `tif`, `cog`, `asc`, `xml`, `wms`, `png` e `pnggeo` sempre geram um arquivo por combinação de tempo e nível. Um pedido de 31 dias × 2 níveis gera 62 imagens. Use `--step` e `--levels` para controlar a quantidade.

## Validação

As conversões foram conferidas com ferramentas independentes em recortes das quatro fontes. O conteúdo do `txt` e dos `.asc` (lidos pelo GDAL, com os metadados do `.aux.xml`) também foi comparado com o NetCDF. O CDO (`cdo import_binary`) leu cada `.ctl` + `.bin` e reproduziu os valores, as coordenadas e os tempos do NetCDF. O rasterio/GDAL leu os GeoTIFF com CRS, extensão e valores corretos, e cada imagem `tif`/`cog` é idêntica, valor a valor, ao tempo e nível correspondentes do NetCDF. O `gdalinfo` confirma `LAYOUT=COG` nos COGs. Os XML passaram na validação contra o XSD oficial da ISO 19139 (versão 2007-04-17). O pacote `wms` foi publicado no **MapServer 8.0.1** e no **GeoServer 2.26.2**. Nos dois, `GetCapabilities` anuncia as dimensões `time` e `elevation`. No GeoServer, o `GetCoverage` (WCS) de cada tempo e nível devolveu exatamente os valores da imagem original. No MapServer, o `GetMap` com `TIME`/`ELEVATION` e as camadas por nível devolveram as imagens esperadas. Os mapas PNG foram conferidos visualmente nas quatro fontes, inclusive na caixa que cruza a linha de data. O GDAL leu os `pnggeo` com CRS EPSG:4326 e os mesmos limites do NetCDF. O binário bruto e o CSV também foram comparados valor a valor com o NetCDF.

# Roteiro de exemplos de extração e conversão

Os comandos abaixo também estão prontos para rodar em `exemplos.sh` (Linux e macOS) e `exemplos.bat` (Windows). Todos usam a rodada `2026121500` e gravam em `saida/` (por fonte), com os arquivos em `saida/<fonte>/2026121500/<formato>/`, exceto quando o `-o` dá o nome do arquivo. Eles foram executados em 18/12/2026; o tempo indicado inclui a leitura do servidor com o cache vazio.

::: dica
Para rodar só um exemplo, copie a linha correspondente. Os roteiros usam os comandos `sismom-subset` e `sismom-convert` quando o pacote está instalado e, se não estiver, `python sismom_subset.py` e `python sismom_convert.py` da pasta do repositório.
:::

## Extração

### Eta: temperatura a 2 m na região de SP, 24 h horárias (NetCDF)

Caixa lon/lat e período em UTC. Sem -f, a saída é NetCDF.

```bash
sismom-subset -s eta -r 2026121500 -v tas --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-16T00 -o saida/eta
```

Gera (6 s):

```text
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600.nc
```

### Eta: chuva horária num ponto (cidade de São Paulo), 3 dias (CSV)

--point pega o ponto de grade mais próximo; a extensão .csv do -o já escolhe o formato.

```bash
sismom-subset -s eta -r 2026121500 -v pr --point -46.63 -23.55 --start 2026-12-15 --end 2026-12-18 -o saida/eta/chuva_sp.csv
```

Gera (8 s):

```text
chuva_sp.csv
```

### Eta: vento e temperatura em 850 e 500 hPa na Região Sul, de 6 em 6 h (3 variáveis em paralelo)

Variáveis 3D (tabela 6hrPlevPt) com --levels. As três são baixadas ao mesmo tempo.

```bash
sismom-subset -s eta -r 2026121500 -v ua va ta --levels 850 500 --bbox -58 -34 -48 -22 --start 2026-12-15 --end 2026-12-17 -o saida/eta
```

Gera (16 s):

```text
eta_va_6hrPlevPt_2026121500_lat-34_-22_lon-58_-48_2026121500-2026121700.nc
eta_ta_6hrPlevPt_2026121500_lat-34_-22_lon-58_-48_2026121500-2026121700.nc
eta_ua_6hrPlevPt_2026121500_lat-34_-22_lon-58_-48_2026121500-2026121700.nc
```

### BESM atmosfera: precipitação diária sobre a América do Sul, 10 dias

Tabela escolhida com var:tabela, porque pr existe em mais de uma.

```bash
sismom-subset -s besm-atmos -r 2026121500 -v pr:day --bbox -82 -56 -34 13 --start 2026-12-16 --end 2026-12-25 -o saida/besm
```

Gera (5 s):

```text
besm-atmos_pr_day_2026121500_lat-56_13_lon-82_-34_2026121600-2026122500.nc
```

### BESM oceano: temperatura do mar de 0 a 100 m no Atlântico Sul, 5 dias

--level-range pega todos os níveis de profundidade no intervalo.

```bash
sismom-subset -s besm-ocean -r 2026121500 -v thetao --level-range 0 100 --bbox -50 -35 -20 -5 --start 2026-12-16 --end 2026-12-20 -o saida/besm
```

Gera (6 s):

```text
besm-ocean_thetao_Oday_2026121500_lat-35_-5_lon-50_-20_2026121612-2026121912.nc
```

### BESM oceano: TSM no Pacífico equatorial, caixa que cruza a linha de data

Longitudes 160 a -160 (ou 160 a 200): o script junta os dois lados.

```bash
sismom-subset -s besm-ocean -r 2026121500 -v tos --bbox 160 -10 -160 10 --start 2026-12-16 --end 2026-12-20 -o saida/besm
```

Gera (4 s):

```text
besm-ocean_tos_Oday_2026121500_lat-10_10_lon160_-160_2026121612-2026121912.nc
```

### MOM regional: perfil de temperatura de 0 a 200 m num ponto ao largo de Salvador, 12 h

Ponto no oceano; um ponto em terra daria só valores ausentes (o script avisa).

```bash
sismom-subset -s mom-regional -r 2026121500 -v thetao --point -37.5 -13.5 --level-range 0 200 --start 2026-12-15T00 --end 2026-12-15T12 --step 6 -o saida/mom/perfil_salvador.csv
```

Gera (7 s):

```text
perfil_salvador.csv
```

### Campo fixo: orografia do Eta na região de SP (GeoTIFF)

Campos fx não têm tempo, então não precisam de --start/--end.

```bash
sismom-subset -s eta -r 2026121500 -v orog:fx --bbox -48 -25 -44 -21 -o saida/eta/orografia_sp.tif
```

Gera (3 s):

```text
orografia_sp_fixo.tif
```

### Estimar antes de baixar: um mês inteiro de umidade específica 3D

--dry-run só mostra o volume que seria lido do servidor.

```bash
sismom-subset -s eta -r 2026121500 -v hus --bbox -48 -25 -44 -21 --dry-run
```

Mostra (31 s):

```text
recorte {'time': 121, 'lev': 22, 'lat': 40, 'lon': 40}: 13,016 MB a ler do servidor
```

## Conversão no próprio recorte (-f)

### GrADS: temperatura a 2 m, de 3 em 3 h

Gera .ctl + .bin; abre no GrADS (open arquivo.ctl) e no CDO (cdo -f nc import_binary arquivo.ctl saida.nc).

```bash
sismom-subset -s eta -r 2026121500 -v tas --bbox -48 -25 -44 -21 --start 2026-12-15 --end 2026-12-16 --step 3 -f grads -o saida/grads
```

Gera (5 s):

```text
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600.ctl
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600.bin
```

### GeoTIFF e COG para QGIS ou WebGIS: um arquivo por horário

tif e cog geram uma imagem por tempo (e por nível).

```bash
sismom-subset -s eta -r 2026121500 -v tas --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-15T06 --step 3 -f tif cog -o saida/gis
```

Gera (4 s):

```text
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121506_2026121500.tif
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121506_2026121503.tif
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121506_2026121506.tif
... e mais 3 arquivo(s)
```

### ASCII Grid + metadados ISO 19139: temperatura em 850 e 200 hPa, 2 dias

Um .asc (com .prj e .aux.xml) e um .xml por tempo e nível.

```bash
sismom-subset -s besm-atmos -r 2026121500 -v ta:day --levels 850 200 --bbox -80 -40 -30 10 --start 2026-12-16 --end 2026-12-17 -f asc xml -o saida/gis
```

Gera (2 s):

```text
besm-atmos_ta_day_2026121500_lat-40_10_lon-80_-30_2026121600-2026121700_2026121600_850.asc
besm-atmos_ta_day_2026121500_lat-40_10_lon-80_-30_2026121600-2026121700_2026121600_850.prj
besm-atmos_ta_day_2026121500_lat-40_10_lon-80_-30_2026121600-2026121700_2026121600_850.asc.aux.xml
... e mais 13 arquivo(s)
```

### ASCII com cabeçalho completo da grade e CSV

txt: um bloco por tempo, com a grade descrita no cabeçalho; csv: tabela longa com a grade em linhas '#'.

```bash
sismom-subset -s eta -r 2026121500 -v pr --bbox -47 -24 -46 -23 --start 2026-12-15T00 --end 2026-12-15T05 -f txt csv -o saida/texto
```

Gera (3 s):

```text
eta_pr_1hr_2026121500_lat-24_-23_lon-47_-46_2026121500-2026121505.txt
eta_pr_1hr_2026121500_lat-24_-23_lon-47_-46_2026121500-2026121505.csv
```

### GeoJSON para mapas web (Leaflet, OpenLayers): TSM ao largo de Salvador

Cada ponto de grade vira um Feature com um valor por tempo nas propriedades.

```bash
sismom-subset -s mom-regional -r 2026121500 -v tos --bbox -38.5 -13.5 -38.0 -13.0 --start 2026-12-15T00 --end 2026-12-15T06 --step 3 -f geojson -o saida/web
```

Gera (4 s):

```text
mom-regional_tos_Ohr_2026121500_lat-13.5_-13_lon-38.5_-38_2026121500-2026121503.geojson
```

### Binário bruto float32 + JSON, para Fortran/C/Python

_raw.bin na ordem (tempo, lat, lon) e um _raw.json com dimensões, coordenadas e undef.

```bash
sismom-subset -s eta -r 2026121500 -v ps --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-15T03 -f bin --undef -999 -o saida/bin
```

Gera (3 s):

```text
eta_ps_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121503_raw.bin
eta_ps_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121503_raw.json
```

### Pacote WMS (MapServer/GeoServer) com tempo e nível

Pasta _wms/ com COGs, XML, mapfile, configuração do GeoServer e publicar_geoserver.sh.

```bash
sismom-subset -s besm-atmos -r 2026121500 -v ta:day --levels 850 200 --bbox -80 -40 -30 10 --start 2026-12-16 --end 2026-12-18 -f wms -o saida/wms
```

Gera (3 s):

```text
besm-atmos_ta_day_2026121500_lat-40_10_lon-80_-30_2026121600-2026121800_wms/
LEIAME.txt
besm_atmos_ta_day_2026121500.map
... e mais 1 arquivo(s)
```

### Mapas PNG: chuva diária na América do Sul, um mapa por dia

Cada mapa tem título (variável, data, nível), escala de cores, costa, países e estados do Brasil.

```bash
sismom-subset -s besm-atmos -r 2026121500 -v pr:day --bbox -82 -56 -34 13 --start 2026-12-16 --end 2026-12-18 -f png -o saida/png
```

Gera (6 s):

```text
besm-atmos_pr_day_2026121500_lat-56_13_lon-82_-34_2026121600-2026121800_2026121600.png
besm-atmos_pr_day_2026121500_lat-56_13_lon-82_-34_2026121600-2026121800_2026121700.png
besm-atmos_pr_day_2026121500_lat-56_13_lon-82_-34_2026121600-2026121800_2026121800.png
```

### PNG georreferenciado para sobrepor no QGIS ou num mapa web

Gera _geo.png + .pgw + .prj + .aux.xml por tempo/nível e uma _legenda.png por nível.

```bash
sismom-subset -s eta -r 2026121500 -v ua --levels 850 --bbox -58 -34 -48 -22 --start 2026-12-15T00 --end 2026-12-15T06 -f pnggeo -o saida/png
```

Gera (5 s):

```text
eta_ua_6hrPlevPt_2026121500_lat-34_-22_lon-58_-48_2026121500-2026121506_850_legenda.png
eta_ua_6hrPlevPt_2026121500_lat-34_-22_lon-58_-48_2026121500-2026121506_2026121500_850_geo.png
eta_ua_6hrPlevPt_2026121500_lat-34_-22_lon-58_-48_2026121500-2026121506_2026121500_850_geo.pgw
... e mais 6 arquivo(s)
```

### Vários formatos de uma vez, mantendo o NetCDF

Com nc na lista, o NetCDF também fica na pasta.

```bash
sismom-subset -s eta -r 2026121500 -v tas pr --bbox -48 -25 -44 -21 --start 2026-12-15T00 --end 2026-12-15T02 -f nc grads csv -o saida/varios
```

Gera (3 s):

```text
eta_pr_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121502.nc
eta_pr_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121502.ctl
eta_pr_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121502.bin
... e mais 5 arquivo(s)
```

## Conversão de NetCDF existentes (`sismom-convert`)

### Converter um NetCDF que já existe para COG e XML

O sismom-convert aceita qualquer NetCDF CF em grade lat/lon, inclusive recortes antigos.

```bash
sismom-convert saida/eta/2026121500/nc/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600.nc --to cog xml -o saida/convertidos
```

Gera (1 s):

```text
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600_2026121500_cog.tif
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600_2026121501_cog.tif
eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600_2026121502_cog.tif
... e mais 47 arquivo(s)
```

### Converter vários NetCDF para GrADS, com outro undef

Aceita vários arquivos (curinga no Linux).

```bash
sismom-convert saida/besm/2026121500/nc/besm-atmos_pr_day_2026121500_lat-56_13_lon-82_-34_2026121600-2026122500.nc --to grads --undef=-9.99e8 -o saida/convertidos
```

Gera (0 s):

```text
besm-atmos_pr_day_2026121500_lat-56_13_lon-82_-34_2026121600-2026122500.ctl
besm-atmos_pr_day_2026121500_lat-56_13_lon-82_-34_2026121600-2026122500.bin
```


# Usando o resultado em Python

```python
import xarray as xr

ds = xr.open_dataset("saida/tos_salvador.nc")
print(ds)
```

```text
<xarray.Dataset> Size: 688B
Dimensions:    (time: 24, bnds: 2, yh: 1, xh: 1)
Coordinates:
  * time       (time) datetime64[ns] 2026-12-15T00:30:00 ... 2026-12-15T23:30:00
  * yh         (yh) float64 -13.0
  * xh         (xh) float64 -38.49
Data variables:
    time_bnds  (time, bnds) datetime64[ns] ...
    tos        (time, yh, xh) float32 ...
Attributes: (12/29)
    ...
    history:     2026-12-17T18:32:00Z: recorte gerado por sismom_subset.py ...
    source_url:  https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/...
```

Exemplos rápidos de análise:

```python
# Série temporal no ponto
ds.tos.squeeze().to_series().plot(title="TSM (°C)")

# Média no tempo de um recorte espacial, em mapa
t2m = xr.open_dataset("saida/eta_tas_1hr_2026121500_lat-25_-21_lon-48_-44_2026121500-2026121600.nc")
(t2m.tas - 273.15).mean("time").plot(cmap="RdYlBu_r")

# Exportar para CSV
ds.tos.squeeze().to_dataframe().to_csv("tos_salvador.csv")
```

Os atributos globais `history` e `source_url` registram quando o recorte foi feito e de qual arquivo ele veio.

# Uso como biblioteca

As funções do script podem ser importadas em outros programas. Com o pacote instalado via pip, importe de `netcdf_subset_tools.subset` (sem instalar, na pasta do repositório, `from sismom_subset import ...` também funciona):

```python
from netcdf_subset_tools.subset import DEFAULT_SOURCES, load_sources, parse_run, pick_files, \
    load_meta, build_selection, write_subset, Query, parse_time

src = load_sources(DEFAULT_SOURCES)["eta"]
run = parse_run("latest", src)
fe = pick_files(src, run, "tas", None)[0]
meta = load_meta(fe.url, "tas")
q = Query(lat_min=-25, lat_max=-21, lon_min=-48, lon_max=-44,
          start=parse_time("2026-12-15"), end=parse_time("2026-12-16"))
sel, new_lon = build_selection(meta, q)
write_subset([(meta, sel, new_lon)], "tas_sp.nc")
```

# Cadastrando fontes no `sources.yaml`

O `sources.yaml` que vem com o pacote fica em `netcdf_subset_tools/sources.yaml` (o caminho aparece com `python -c "import netcdf_subset_tools as n; print(n.PACKAGE_SOURCES)"`). Para cadastrar fontes sem mexer na instalação, escreva um arquivo seu e indique-o com `--sources minhas_fontes.yaml` ou com a variável de ambiente `SISMOM_SOURCES` (por exemplo, `export SISMOM_SOURCES=~/minhas_fontes.yaml` no `.bashrc`).

Desde a versão 1.17, o arquivo do usuário **se soma** ao do pacote, e por isso só precisa ter o que muda:

- **fonte nova:** é acrescentada às do pacote e herda os `defaults` dele (servidor do CPTEC e padrão de nomes do SisMOM), a não ser que o arquivo traga os seus. Numa fonte do mesmo servidor, basta o `path`;
- **fonte com o nome de uma do pacote:** só os campos escritos mudam (ex.: `eta: {base_url: https://espelho.exemplo/sismom/}` troca só o servidor do Eta). Os `defaults` do arquivo do usuário valem para as fontes escritas nele, mas não mexem nas outras fontes do pacote;
- **`fonte: null`:** tira a fonte do pacote da lista;
- **`substituir: true`** no topo do arquivo: ele vale sozinho, sem as fontes do pacote (como até a versão 1.16).

Assim, as fontes que o pacote ganhar numa versão nova aparecem sozinhas, sem precisar atualizar a cópia.

```yaml
# ~/minhas_fontes.yaml: só o que muda em relação ao pacote
sources:
  wrf:                          # fonte nova no mesmo servidor
    description: WRF regional
    path: '{run}/regional/wrf/'
  besm-ocean: null              # esconde uma fonte do pacote
```

O arquivo tem duas seções. Em `defaults` ficam os valores comuns a todas as fontes, e em `sources` fica cada fonte. Os campos de uma fonte substituem os de `defaults`.

```yaml
defaults:
  base_url: https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/
  runs_url: https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/
  run_regex: '\d{10}'
  filename_regex: '^(?P<variable>.+)_(?P<table>[^_]+)_(?P<source_id>[^_]+)_...\.nc$'

sources:
  eta:
    description: Eta 4.4.1 regional, atmosfera, 10 km
    path: '{run}/regional/eta/'
```

| Campo | Obrigatório | Descrição |
|---|---|---|
| `path` | sim | pasta dos arquivos de uma rodada, relativa a `base_url`. Aceita `{run}`, `{yyyy}`, `{mm}`, `{dd}` e `{hh}` |
| `base_url` | sim (pode vir de `defaults`) | raiz HTTP(S) dos dados |
| `filename_regex` | sim (pode vir de `defaults`) | expressão regular do nome dos arquivos. Precisa dos grupos `variable` e `table`; o grupo `period` é opcional |
| `runs_url` | não | página onde as rodadas são listadas (padrão: `base_url`) |
| `run_regex` | não | formato do nome das pastas de rodada (padrão: `\d{10}`) |
| `description` | não | texto exibido em `--list-sources` e no modo interativo |
| `acumulacao` | não | o que os valores de cada variável representam, para o `--acumular`, quando o arquivo não traz a unidade. Ex.: `pr: {unidade: m, tipo: total}`, `pr: {unidade: "kg m-2 s-1", tipo: taxa}` ou `pr: {unidade: mm, tipo: acumulado, zera: 24h}` (veja [Acumulados em janelas](#acumulados-em-janelas---acumular)) |

## Exemplo: nova fonte no mesmo servidor

Se o SisMOM publicar outro modelo em `{run}/regional/wrf/`, basta um arquivo do usuário com:

```yaml
sources:
  wrf:
    description: WRF regional (exemplo)
    path: '{run}/regional/wrf/'
```

## Exemplo: fonte em outro servidor, com outro padrão de nomes

```yaml
sources:
  meu-modelo:
    description: Saídas do modelo X (pastas por ano/mês)
    base_url: https://servidor.exemplo/dados/
    runs_url: https://servidor.exemplo/dados/2026/12/
    run_regex: '\d{10}'
    path: '{yyyy}/{mm}/{run}/'
    filename_regex: '^(?P<variable>[a-z0-9]+)_(?P<table>[a-z0-9]+)\.nc$'
```

O servidor precisa publicar uma listagem de diretório em HTML (como a do Apache) e aceitar requisições HTTP Range. Os arquivos precisam ser NetCDF4/HDF5.

## Vários arquivos por variável

Se `filename_regex` tiver o grupo `period` (por exemplo `20261215-20261231`) e uma variável estiver dividida em vários arquivos, o script usa só os arquivos que cobrem o período pedido e **junta todos no eixo do tempo** num único NetCDF.

# Referência de opções

| Opção | Descrição |
|---|---|
| `--sources ARQ` | arquivo YAML de fontes do usuário, somado ao `sources.yaml` do pacote (padrão: a variável `SISMOM_SOURCES`, se definida) |
| `-s`, `--source` | fonte cadastrada |
| `-r`, `--run` | rodada: `AAAAMMDDHH`, `AAAAMMDD`, `AAAA-MM-DD` ou `latest` (padrão) |
| `-v`, `--var` | uma ou mais variáveis, opcionalmente no formato `var:tabela` |
| `--table` | tabela padrão para todas as variáveis |
| `--bbox` | `LON_MIN LAT_MIN LON_MAX LAT_MAX` |
| `--lat`, `--lon` | limites `MIN MAX` separados |
| `--point` | `LON LAT`, ponto de grade mais próximo |
| `--start`, `--end` | período em UTC, inclusivo |
| `--step` | 1 a cada N passos de tempo |
| `--levels` | níveis exatos |
| `--level-range` | intervalo de níveis `MIN MAX` |
| `-o`, `--output` | pasta de saída, ou nome do arquivo quando há uma variável (a extensão escolhe o formato se `-f` não for dado) |
| `-f`, `--format` | formatos de saída: `nc` (padrão), `grads`, `bin`, `tif`, `cog`, `asc`, `txt`, `csv`, `geojson`, `xml`, `wms`, `png`, `pnggeo` |
| `--undef` | valor de dado ausente nos formatos convertidos |
| `--csv-sem-cabecalho` | CSV só com a linha de colunas, sem as linhas `#` da grade |
| `--max-gb` | volume máximo **lido do servidor** (comprimido) por variável (padrão 3; `0` = sem limite). O tamanho descomprimido aparece na linha `recorte`, e o espaço em disco do resultado é conferido antes de baixar |
| `-j`, `--jobs` | quantas variáveis processar em paralelo (padrão automático: metade dos núcleos, até 8, limitado pela memória livre; ou `SISMOM_JOBS`) |
| `--concurrency` | requisições HTTP simultâneas, somando todas as variáveis (padrão automático: 4 por núcleo, de 8 até o teto de 32; ou `SISMOM_CONCURRENCY`) |
| `--mem-gb` | memória para os lotes de blocos, em GB (padrão: 40% da memória livre, até 16 GB; ou `SISMOM_MEM_GB`) |
| `--hardware` | mostra o paralelismo escolhido para a máquina e sai |
| `--no-stream` | baixa o recorte inteiro antes de converter, em vez de converter por blocos de tempo enquanto baixa |
| `--no-cache` | não usa nem grava o cache local |
| `--refresh-cache` | ignora o cache desta vez e o regrava com o que vier do servidor |
| `--clear-cache` | apaga o cache local e sai |
| `--complevel` | compressão da saída, 0 a 9 (padrão 4) |
| `--list-sources` | lista as fontes e sai |
| `--list-runs` | lista as rodadas da fonte e sai |
| `--list-vars` | lista as variáveis da rodada e sai |
| `-l`, `--long-names` | com `--list-vars`, mostra o nome longo e a unidade no lugar do nome do arquivo |
| `--short-names` | no modo interativo, lista só `var:tabela`, sem os nomes longos |
| `--info` | mostra os metadados da variável e sai |
| `--list-levels` | lista os níveis verticais de todos os arquivos da rodada e sai |
| `--dry-run` | só estima o volume a ler |
| `-i`, `--interactive` | modo interativo |
| `-q`, `--quiet` | silencioso (só imprime o caminho dos arquivos gerados) |

**Código de saída:** o script termina com `0` quando tudo deu certo e com `1` quando houve erro em alguma variável, o que facilita o uso em scripts e no cron.

# Desempenho e boas práticas

Nos arquivos do SisMOM, cada bloco comprimido (*chunk*) guarda **um passo de tempo (e um nível) do domínio inteiro**. Por isso:

- **o custo depende do número de tempos e níveis**, não do tamanho da área. Recortar 1 ponto ou o Brasil inteiro custa praticamente o mesmo;
- cada passo de tempo do Eta ocupa uns 4 MB no servidor. Um mês inteiro de uma variável horária dá uns 2,9 GB;
- as variáveis 3D (`6hrPlevPt`) multiplicam isso pelo número de níveis. Por exemplo, `hus` completo exige ler 13 GB.

## Leituras em paralelo

- **Variáveis:** com várias variáveis no mesmo comando, até `-j` delas são processadas ao mesmo tempo. Enquanto uma baixa blocos, outra lê metadados, descomprime ou converte. As `--concurrency` conexões são divididas entre elas.
- **Blocos:** cada variável baixa os blocos em lotes de até 64 requisições HTTP Range. O lote seguinte já é baixado enquanto o atual é descomprimido (em várias threads) e gravado. O tamanho do lote é escolhido para caber na memória reservada.
- **Falhas de rede:** o servidor às vezes derruba conexões (`Server disconnected`). Os trechos que falham são pedidos de novo até 4 vezes, com espera crescente, sem recomeçar o recorte.

## Ajuste automático ao hardware

Desde a versão 1.12, o paralelismo é calculado a cada execução a partir da máquina onde o script roda. Os limites de afinidade de CPU e de contêiner (cgroups do Docker e do Kubernetes) são respeitados:

| O quê | Padrão automático | Para fixar |
|---|---|---|
| Variáveis em paralelo | metade dos núcleos, no máximo 8, com pelo menos 256 MB de lote para cada uma, e nunca mais que o número de variáveis pedidas | `-j N` ou `SISMOM_JOBS` |
| Conexões ao servidor (soma de todas as variáveis) | 4 por núcleo, no mínimo 8, até o teto | `--concurrency N` ou `SISMOM_CONCURRENCY` |
| Teto de conexões ao servidor | 32, sempre respeitado, inclusive quando `--concurrency` pede mais | `SISMOM_MAX_CONNECTIONS` |
| Memória para os lotes de blocos | 40% da memória livre, entre 256 MB e 16 GB | `--mem-gb X` ou `SISMOM_MEM_GB` |
| Threads de descompressão | uma por núcleo, de 2 a 16 | (automático) |

O teto de conexões protege o servidor do CPTEC: ele limita o próprio cliente HTTP, então nenhuma combinação de opções abre mais conexões simultâneas do que ele permite. Os argumentos da linha de comando têm prioridade sobre as variáveis de ambiente, e estas sobre o cálculo automático.

Para ver o que foi escolhido, sem baixar nada:

```text
$ sismom-subset --hardware
esta máquina: 22 núcleos, 12.1 GB livres
  -> 8 variável(is) em paralelo, 32 conexões (teto 32), 16 threads de descompressão, 4.9 GB para os lotes
  lotes por variável: até 622 MB, 4 conexões cada
```

Sem `-q`, cada recorte também mostra essa linha no início. Exemplos de ajuste:

```bash
sismom-subset -s eta --var tas pr uas vas -j 2 ...           # menos variáveis ao mesmo tempo
sismom-subset -s eta --var tas --mem-gb 1 ...                # máquina com pouca memória livre
export SISMOM_CONCURRENCY=8                                  # rede lenta ou compartilhada
export SISMOM_MAX_CONNECTIONS=16                             # teto mais baixo para toda a equipe
```

Na prática, o tempo de um recorte depende mais da conexão com o servidor do que do processador. Num notebook com 22 núcleos (Core Ultra 7 155H, 32 GB), em 18/12/2026, os três pedidos de teste levaram, com o cache vazio, de 3 a 15 s tanto com os valores fixos antigos (4 variáveis, 16 conexões) quanto com o ajuste automático. A variação entre repetições, que vem da rede, foi maior que a diferença entre os dois. O ajuste faz diferença nas pontas: em máquinas pequenas, ele evita abrir conexões e lotes demais para a memória disponível, e em servidores com muitos núcleos e uma rede boa, ele usa mais conexões, sempre até o teto.
## Recortes grandes: memória, disco e conversão em fluxo

Desde a versão 1.13, o tamanho do recorte não limita mais a memória. O Eta `ta` com o domínio inteiro, 121 tempos e 22 níveis, por exemplo, lê 10,8 GB do servidor e tem uns 20 GB descomprimidos, mais que a memória livre da maioria das máquinas. A memória usada depende do ajuste ao hardware (os lotes de blocos), e não do tamanho do pedido:

- **Gravação:** os blocos são gravados no NetCDF à medida que chegam, lote a lote.
- **Conversão:** os formatos leem uma grade (um tempo e um nível) por vez. GrADS, binário, CSV e TXT são gravados aos pedaços, e a escala de cores dos PNG é calculada com uma amostra dos valores.
- **Conversão em fluxo:** quando os formatos pedidos são todos de uma imagem por tempo e nível (`tif`, `cog`, `png`, `pnggeo`, `asc`, `xml`), sem `nc`, e o recorte passa de 256 MB descomprimidos, o script trabalha por blocos de tempo de uns 512 MB. Ele baixa um bloco, converte esse bloco numa outra thread enquanto baixa o seguinte e apaga o NetCDF temporário do bloco. A primeira imagem sai em segundos, e o disco temporário fica limitado a uns dois blocos. Nesse modo, a escala de cores de cada nível dos PNG é calculada no primeiro bloco e vale para os seguintes, então todas as imagens continuam comparáveis. Para baixar tudo antes de converter, use `--no-stream`.
- **Antes de baixar:** a linha `recorte` mostra o volume a ler do servidor (o que o `--max-gb` limita) e o tamanho descomprimido. O script estima o espaço em disco do resultado (NetCDF, imagens, CSV...) e para antes de começar se ele não couber na pasta de saída. O `--dry-run` mostra essa estimativa.

```text
$ sismom-subset -s eta -v ta -f cog png --max-gb 12 -o eta_ta/
  recorte {'time': 121, 'lev': 22, 'lat': 1061, 'lon': 1806}: 10,776 MB a ler do servidor (20,403 MB descomprimido)
  em fluxo: 41 bloco(s) de até 3 tempo(s); cada bloco é convertido enquanto o seguinte é baixado
  bloco 1/41 baixado; convertendo
  ...
```

Num teste com 5 tempos e 22 níveis do `ta` do Eta (843 MB descomprimidos), o pico de memória caiu de 1,6 para 1,2 GB no recorte, e de 2,5 para 1,4 GB na conversão para GrADS, COG e PNG. Os arquivos gerados são idênticos aos da versão anterior. O tempo de recortes com PNG é dominado pelo desenho dos mapas, cerca de 1 s por imagem.

## Cache local de metadados

Na primeira vez que um arquivo é usado, o script guarda em disco a listagem da rodada, os metadados da variável (coordenadas, tempos, atributos e variáveis auxiliares), a posição dos blocos já consultados e os nomes longos de `--list-vars -l`. Nas vezes seguintes, isso vem do cache.

- **Onde:** `~/.cache/sismom_subset` (ou `$XDG_CACHE_HOME/sismom_subset`). Para usar outra pasta, por exemplo uma compartilhada pela equipe, defina `SISMOM_CACHE=/caminho`.
- **Validade:** os metadados são conferidos pelo `ETag` do arquivo no servidor (uma requisição `HEAD`), então um arquivo regravado é relido. A lista de rodadas vale 10 minutos e a lista de arquivos de uma rodada vale 1 hora.
- **Controle:** `--refresh-cache` relê tudo do servidor e regrava o cache, `--no-cache` desliga o cache e `--clear-cache` apaga a pasta. O cache ocupa pouco: uns 40 kB por arquivo usado.

**Índice de blocos sob demanda.** Antes, o script lia o índice de blocos inteiro de cada arquivo. Num arquivo como o `thetao` horário do MOM (75 níveis × 744 horas, cerca de 56 mil blocos), isso exigia milhares de leituras pequenas e sequenciais, e o recorte parecia travado. Agora o script consulta só a posição dos blocos do recorte e guarda essas posições no cache.

## Antes e depois

Medidas de 18/12/2026, no mesmo computador e na mesma rede, com a rodada 2026121500. Cada número vem de uma única execução, então tome como ordem de grandeza. "Primeira vez" é com o cache vazio. "Com cache" é a mesma chamada repetida.

| Pedido | Versão anterior | Nova, primeira vez | Nova, com cache |
|---|---|---|---|
| Eta: `tas pr uas vas`, 24 h horárias, região de SP | 61 s ¹ | 22 s | 8,5 s |
| BESM: `ta:day ua:day`, 850 e 200 hPa, rodada inteira (31 dias) | 39 s | 12,6 s | 4,5 s |
| MOM: `thetao` horário, 5 níveis (0–10 m), 2 horários | 481 s (8 min) | 7,3 s | 4,1 s |
| `--list-vars -l` do Eta (72 arquivos) | 9,5 s | 7,6 s | 0,6 s |

¹ Soma de quatro chamadas, uma por variável. Com as quatro no mesmo comando, a versão anterior falhou nas três tentativas com `Server disconnected`. A nova repete os trechos que falham.

Os recortes da versão nova são idênticos, valor a valor, aos da anterior.

Recomendações:

1. Use `--dry-run` antes de pedidos grandes.
2. Limite o período com `--start`/`--end` e use `--step` quando não precisar de todos os horários.
3. Em variáveis 3D, escolha os níveis com `--levels`.
4. Para baixar várias regiões do mesmo período, vale mais baixar uma vez o domínio maior e recortar localmente, porque o custo de leitura é o mesmo.
5. O limite padrão de 3 GB (lidos do servidor) evita downloads acidentais muito grandes. Ajuste com `--max-gb`. Recortes maiores que a memória funcionam (veja [Recortes grandes](#recortes-grandes-memória-disco-e-conversão-em-fluxo)), mas confira o espaço em disco com `--dry-run`.
6. Peça várias variáveis num só comando (`--var tas pr uas vas`), em vez de uma chamada por variável, para que elas sejam baixadas em paralelo.
7. Em scripts e no cron, mantenha o cache ligado. Para forçar a releitura de uma rodada que ainda estava sendo publicada, use `--refresh-cache`.

# Solução de problemas

| Mensagem | Causa e solução |
|---|---|
| `'tas' existe em mais de uma tabela` | use `--var tas:day` ou `--table day` |
| `variável 'x' não existe em ...` | confira o nome com `--list-vars`; a mensagem lista as disponíveis |
| `rodada ... não tem arquivos da fonte` | a rodada ainda não foi publicada ou não tem esse modelo; veja `--list-runs` ou use `latest` |
| `latitude/longitude fora do domínio` | a área pedida está fora da grade do modelo; veja os limites com `--info` |
| `nível X não existe; disponíveis: ...` | use um dos níveis listados ou `--level-range` |
| `precisaria ler N GB (limite 3 GB)` | reduza o período ou os níveis, ou aumente `--max-gb` |
| `aviso: todos os valores do recorte são ausentes` | a área ou o ponto caiu só em terra numa variável de oceano (ou o contrário); tente um ponto próximo |
| `falha ao ler N bloco(s)` | o servidor derrubou as conexões mesmo depois de 4 tentativas; rode de novo ou reduza `--concurrency` (ou `SISMOM_CONCURRENCY`) |
| metadados ou lista de arquivos desatualizados | use `--refresh-cache` (ou `--clear-cache`) |
| `não é NetCDF4/HDF5` | o arquivo está em outro formato (NetCDF3, GRIB, GrADS); o script só lê NetCDF4 |
| `não encontrado: https://...` ou erro de conexão | verifique o acesso a `ftp.cptec.inpe.br` e as variáveis de proxy |

As rodadas antigas com outra organização, como `2026083100` (arquivos GrADS e pastas `2D/` e `3D/`), não seguem o padrão de nomes e por isso não aparecem em `--list-vars`.

# Como funciona

1. **Catálogo:** o script lê a listagem HTML da pasta da rodada e identifica os arquivos pelo `filename_regex`.
2. **Metadados:** abre o arquivo remoto com `fsspec` + `h5py` e lê só o cabeçalho HDF5: coordenadas, atributos e tempos. Tudo vai para o cache local, validado pelo `ETag` do arquivo.
3. **Seleção:** detecta os eixos pelos atributos CF (`units`, `axis`, `standard_name`), então funciona com `lat`/`lon`, `yh`/`xh`/`xq`, `lev`/`z_l` etc. Depois calcula quais blocos cruzam a área, o período e os níveis pedidos e consulta na árvore B do HDF5 só a posição e o tamanho desses blocos, que também vão para o cache.
4. **Leitura:** baixa esses blocos em paralelo com HTTP Range, em lotes, repetindo os que falham. Enquanto um lote é baixado, o anterior é descomprimido em várias threads (deflate, shuffle, fletcher32). Várias variáveis rodam em paralelo.
5. **Escrita:** copia só a área pedida para um NetCDF4 de saída, lote a lote, sem carregar tudo na memória. O arquivo é gravado como `.part` e renomeado no fim, então um arquivo `.nc` na pasta está sempre completo.
6. **Conversão:** se `-f` pedir outros formatos (GrADS, binário, GeoTIFF, COG, ASCII, CSV, GeoJSON, XML, WMS), o NetCDF recém-gravado é convertido na hora. Se `nc` não estiver na lista, o NetCDF fica numa pasta temporária e é apagado depois da conversão.

# Anexo: API HTTP

O mesmo recorte também está disponível como API web (FastAPI) no pacote `eta-subset-api`. Para rodar:

```bash
uvicorn app.main:app --port 8000
```

Exemplo de chamada:

```bash
curl -OJ "http://localhost:8000/subset/2026121500/tas?bbox=-48,-25,-44,-21&start=2026-12-15T00&end=2026-12-16T00"
```

A documentação interativa fica em `http://localhost:8000/docs`. Hoje a API atende só à fonte `eta`.

# Histórico de versões

As versões seguem a numeração do manual. O projeto passou a ser versionado no Git na v1.9;
as entradas anteriores resumem o desenvolvimento de 15 a 18 de dezembro de 2026.

## v1.21 (21/12/2026)

- `--version` em `sismom-subset` e `sismom-convert` mostra a versão instalada (ex.: `sismom-subset 1.21`).
- `--interpolar` em `sismom-subset` e `sismom-convert`: PNG em contornos preenchidos, interpolados entre os pontos de grade (como o shaded do GrADS), em vez de uma caixa com o valor de cada ponto. Usa as faixas da escala operacional, ou 20 faixas de valores redondos com `--paleta auto`. `PNG_INTERPOLADO` liga o mesmo na biblioteca (usado pelo eta-clima-tools). O `pnggeo` continua com um pixel por ponto.

## v1.20 (21/12/2026)

- Lendo do disco, o log diz "MB a ler do disco" (antes dizia sempre "do servidor"); o mesmo vale para a mensagem do `--max-gb`.
- `--var` com números (ex.: `--var tas -48 -25 -44 -21`) para com uma mensagem clara: são coordenadas que perderam a opção. Acontece ao colar um comando com `> ` no início da linha de continuação: o shell lê o `>` como redirecionamento, grava a saída num arquivo com o nome da opção seguinte (`--bbox`) e os números vão para o `--var`. Antes, o recorte saía com o domínio inteiro e um erro por número.

## v1.19 (21/12/2026)

- Uso interno no INPE: com o disco do SisMOM montado (`/pesq/dados/sismom/SisMOM/sismom_forecast` no cluster, `/dados/sismom/SisMOM/sismom_forecast` nas outras servidoras), as rodadas, as listagens e os arquivos são lidos direto do disco, sem passar pelo servidor. Vale para todas as fontes do pacote (campo `disco` do `sources.yaml`). `--disco DIR` ou `SISMOM_DISCO` indicam outra pasta, e `--disco nenhum` volta ao servidor.
- Uma rodada que ainda não está no disco é lida do servidor. Se um arquivo do disco não entrega os primeiros bytes em 20 s (NFS com arquivo em camada lenta), aquele arquivo é lido do servidor, com aviso (`SISMOM_DISCO_ESPERA` muda a espera; 0 espera sempre). A trava de arquivo do HDF5 é desligada na leitura do disco (`HDF5_USE_FILE_LOCKING=FALSE`, se não definida), porque pode ficar parada em NFS.
- Uma fonte do usuário que troca o `base_url` sem dizer o `disco` não herda o disco do SisMOM.

## v1.18 (19/12/2026)

- Calendários não padrão (`360_day`, `noleap`...) nas conversões: os tempos viram datas cftime em vez de serem descartados, então csv, txt, tif, cog, asc, xml, geojson, wms e png passam a mostrar a data (inclusive 30 de fevereiro no 360_day). Antes esses arquivos saíam como "campo fixo", sem data.
- GrADS: `options 365_day_calendar` para o calendário de 365 dias; no `360_day`, que o GrADS não representa, o `.ctl` ganha um aviso e a conversão emite um alerta.
- Acumulado: recusa com mensagem clara os calendários não padrão (ainda não suportados).

## v1.17 (18/12/2026)

- O arquivo de fontes do usuário (`--sources` ou `SISMOM_SOURCES`) se soma ao `sources.yaml` do pacote, em vez de substituí-lo: basta escrever as fontes novas, que herdam o servidor e o padrão de nomes do pacote. Fontes de mesmo nome mudam só nos campos escritos, `fonte: null` tira uma fonte do pacote e `substituir: true` no topo do arquivo volta ao comportamento anterior.
- `PACKAGE_SOURCES` aponta para o `sources.yaml` do pacote.
- Manual: como abrir o NetCDF no GrADS (`sdfopen`).

## v1.16.1 (18/12/2026)

- Acumulado: o nome dos arquivos deixa de levar `_cada6h` (o passo entre janelas). Fica só `_acum24h`, e cada imagem já traz a data de validade do acumulado (o fim da janela).

## v1.16 (18/12/2026)

- Mapas PNG (`png` e `pnggeo`) com as escalas de cores das figuras operacionais do SisMOM (`sismom_fig/sismom_oper` no FTP do CPTEC): mesmos níveis, mesmas cores e mesmas unidades (°C, hPa, mm, g/kg) para Eta (`pr`, `psl`, `tas`, `sfcWind`), BESM atmosfera (`huss`, `pr`, `tas`), BESM oceano e MOM regional (`so`, `sos`, `thetao`, `tos`), e para a precipitação acumulada com `--acumular`. A conversão de unidade vale só para a imagem.
- Variáveis sem figura operacional continuam com a escala automática. `--paleta auto` usa a escala automática para todas.
- Novo módulo `netcdf_subset_tools/paletas.py` com as escalas.

## v1.15 (18/12/2026)

- Campos acumulados em janelas de tempo: `--acumular DURAÇÃO` (ex.: `24h`, `6h`, `3d`), com `--acum-inicio` (início da primeira janela; padrão: `--start` ou a condição inicial) e `--acum-passo` (avanço entre janelas; padrão: a própria duração). Janelas móveis que se sobrepõem são permitidas, e cada tempo é lido uma vez só: a soma é feita em fluxo, com um campo 2D por nível para cada janela aberta.
- O que cada valor representa (total no intervalo, taxa média ou acumulado que zera) vem da unidade do arquivo ou, quando o arquivo não informa, do novo bloco `acumulacao` da fonte no `sources.yaml`. Precipitação, neve e fluxos de água saem em mm. O intervalo de cada registro vem de `time_bnds`, quando existe.
- Cadastrados: Eta `pr`, `prc`, `prge`, `prsn` (acumulado no intervalo de cada registro, em metros: 1 h na tabela horária, 6 h numa de 6 h; o `long_name` "Total 6h Precip." do arquivo horário é herdado). `--step` não combina com `--acumular` e BESM atmosfera `pr`, `prc`, `prsn` diários (mm no dia). O BESM oceano informa `kg m-2 s-1` no próprio arquivo.
- `--acum-unidade`, `--acum-tipo` e `--acum-zera` ajustam a convenção na linha de comando. O `sismom-convert` também ganha `--acumular`, para NetCDF que já existem.
- O resultado funciona com todos os formatos (`-f`) e com as pastas por rodada, e leva `_acum24h` (e `_cada6h`, quando o passo é outro) no nome. O NetCDF traz `time_bnds` com o início e o fim de cada janela, e o horário de cada campo é o fim da janela.

## v1.14 (18/12/2026)

- Saída organizada por data da condição inicial e por formato: com `-o pasta/`, os arquivos vão para `pasta/<rodada>/<formato>/` (ex.: `saida/2026121800/nc/`, `saida/2026121800/png/`). `--flat` mantém o comportamento anterior. `-o arquivo.ext` (uma variável) não muda.
- Roteiros de exemplos e manual com os novos caminhos.

## v1.13 (18/12/2026)

- Correção: recortes grandes (ex.: Eta `ta` com o domínio inteiro, 121 tempos e 22 níveis, uns 20 GB descomprimidos) eram mortos por falta de memória (`Killed`) depois do download. A verificação de "todos os valores ausentes" lia o recorte inteiro, e as conversões carregavam tudo na memória. Agora as duas leem um tempo/nível por vez.
- GrADS, binário, CSV e TXT são gravados aos pedaços, e a escala de cores dos PNG usa uma amostra dos valores.
- Conversão em fluxo: `tif`, `cog`, `png`, `pnggeo`, `asc` e `xml` de recortes grandes são gerados por blocos de tempo, cada bloco convertido enquanto o seguinte é baixado (`--no-stream` desliga).
- Antes de baixar, o script mostra o tamanho descomprimido e confere se o resultado cabe no disco. O `--max-gb` continua medindo o que é lido do servidor (comprimido), e o manual passa a dizer isso.

## v1.12 (18/12/2026)

- Paralelismo ajustado automaticamente ao hardware: variáveis em paralelo (metade dos núcleos, até 8, limitado pela memória livre), conexões ao servidor (4 por núcleo, de 8 até 32), threads de descompressão (uma por núcleo, até 16) e tamanho dos lotes de blocos (cabem em 40% da memória livre). Respeita a afinidade de CPU e os limites de contêiner (cgroups).
- Teto de conexões simultâneas ao servidor do CPTEC, aplicado no próprio cliente HTTP (padrão 32, `SISMOM_MAX_CONNECTIONS`).
- Novas opções `--mem-gb` e `--hardware`. `-j` e `--concurrency` passam a ter padrão automático. Variáveis de ambiente `SISMOM_JOBS`, `SISMOM_CONCURRENCY` e `SISMOM_MEM_GB`.
- Manual com a seção "Ajuste automático ao hardware".

## v1.11.1 (18/12/2026)

- O `--help` mostra os exemplos com o nome do comando em uso: `sismom-subset`/`sismom-convert` quando instalado via pip, `python sismom_subset.py` na pasta do repositório e `python -m netcdf_subset_tools` como módulo. Na v1.11, os exemplos do help instalado ainda diziam `python sismom_subset.py`, que falha fora da pasta do repositório.
- `sismom-convert --help` passa a trazer exemplos.
- README e manual usam os comandos `sismom-subset` e `sismom-convert` nos exemplos.
- `exemplos.sh` e `exemplos.bat` usam os comandos instalados quando existem e, senão, os scripts da pasta.
- Tag `stable`, que aponta para a versão estável mais recente: `pip install "netcdf-subset-tools[all] @ git+https://github.com/JorgeLGomes/netcdf-subset-tools@stable"`.

## v1.11 (18/12/2026)

- Pacote pip `netcdf-subset-tools` (`pyproject.toml`), instalável direto do GitHub (`pip install "netcdf-subset-tools[all] @ git+https://github.com/JorgeLGomes/netcdf-subset-tools"`) ou pelo `.whl` da release.
- Comandos `sismom-subset` e `sismom-convert` (e `python -m netcdf_subset_tools`), criados na instalação.
- Extras opcionais: `[gis]` (rasterio), `[mapas]` (matplotlib) e `[all]`.
- O código passa para o pacote `netcdf_subset_tools/` (`subset.py`, `converter.py`), com `sources.yaml` e `contornos.json.gz` como dados do pacote. `sismom_subset.py` e `sismom_convert.py` continuam na raiz como atalhos, então `python sismom_subset.py ...` e `from sismom_subset import convert` seguem funcionando sem instalar.
- Variável de ambiente `SISMOM_SOURCES` para indicar outro cadastro de fontes.
- Manual e README com o capítulo de instalação via pip.

## v1.10 (18/12/2026)

- Novo formato `png`: um mapa por tempo e nível, com título (variável, unidade, data, nível, modelo), escala de cores por tipo de variável (igual para todos os tempos de um nível), costa, países e estados do Brasil (Natural Earth 1:50 m, em `contornos.json.gz`).
- Novo formato `pnggeo`: PNG georreferenciado (`.pgw`, `.prj`, `.aux.xml`) para sobrepor em GIS e mapas web, com uma legenda por nível.
- `-o arquivo.png` escolhe o formato `png`. `matplotlib` passa a ser dependência opcional.
- Dois exemplos novos no roteiro (21 no total).

## v1.9 (18/12/2026)

- Roteiro com 19 exemplos de extração e conversão (`exemplos.sh` e `exemplos.bat`) e capítulo correspondente no manual.
- Correção no manual: o valor negativo de `--undef` precisa ser passado como `--undef=-9.99e8`.

## v1.8 (18/12/2026)

- `tif` passa a gerar uma imagem por tempo e nível.
- Novos formatos: `cog` (Cloud Optimized GeoTIFF), `xml` (metadados ISO 19115/19139 por imagem) e `wms` (pasta pronta para MapServer e GeoServer, com dimensões TIME e ELEVATION).
- Variáveis processadas em paralelo (`-j`), download dos blocos em lotes com pipeline rede/CPU e repetição dos trechos que falham (`Server disconnected`).
- Cache local de listagens, metadados e posição dos blocos (`~/.cache/sismom_subset`, validado pelo ETag), com `--no-cache`, `--refresh-cache` e `--clear-cache`.
- Índice de blocos consultado sob demanda: recortes 3D do MOM caíram de 481 s para cerca de 7 s.

## v1.7 (18/12/2026)

- Manual atualizado: opções de saída (`-f`, extensão do `-o`), exemplos de `.ctl` e `.txt` regenerados, etapa de conversão em "Como funciona".
- Título do `.ctl` passa a citar `sismom_subset.py` e o arquivo de origem no servidor.

## Até a v1.6 (15 a 18/12/2026)

- API HTTP (FastAPI) de recorte por área dos NetCDF do Eta (`api/`).
- Script de linha de comando para uma fonte (`api/eta_subset.py`), depois generalizado para qualquer fonte do SisMOM com cadastro em `sources.yaml` (`sismom_subset.py`).
- Modo interativo, com nomes longos das variáveis e pergunta de níveis só quando há eixo vertical.
- `--list-levels` e documento com os níveis de cada arquivo (`docs/niveis.*`).
- Conversão para GrADS, binário bruto, GeoTIFF, Esri ASCII Grid, ASCII com cabeçalho da grade, CSV (com a grade no cabeçalho) e GeoJSON, integrada ao recorte (`-f`) e disponível em `sismom_convert.py`.
- Manual de uso em PDF e HTML.

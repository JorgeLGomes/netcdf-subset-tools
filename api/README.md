# eta-subset-api

API HTTP (FastAPI) para baixar **recortes por área** — e opcionalmente por período e nível — dos NetCDF das previsões do modelo **Eta** (SisMOM/CPTEC) publicados em
`https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/<AAAAMMDDHH>/regional/eta/`.

A API **não baixa o arquivo inteiro**: os arquivos são NetCDF4/HDF5 e o servidor aceita HTTP Range, então ela lê só os metadados e os blocos (chunks) que cruzam o recorte, em paralelo, e devolve um NetCDF4 pequeno, com coordenadas, atributos CF e `_FillValue` preservados.

## Como rodar

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Ou com Docker:

```bash
docker build -t eta-subset-api .
docker run -p 8000:8000 eta-subset-api
```

Documentação interativa (Swagger): http://localhost:8000/docs

## Endpoints

| Método | Caminho | O que faz |
|---|---|---|
| GET | `/runs` | Lista as rodadas (`AAAAMMDDHH`) disponíveis no FTP |
| GET | `/runs/{run}/variables` | Lista as variáveis da rodada (nome, tabela/frequência, tamanho) |
| GET | `/runs/{run}/variables/{var}` | Domínio, período, passo de tempo, níveis e layout dos chunks |
| GET | `/subset/{run}/{var}` | Devolve o recorte em NetCDF4 |

`run` aceita `latest` (rodada mais recente que já tem arquivos do Eta publicados).

### Parâmetros de `/subset`

| Parâmetro | Exemplo | Observação |
|---|---|---|
| `lat_min`, `lat_max`, `lon_min`, `lon_max` | `-25`, `-21`, `-48`, `-44` | Graus. Longitude em −180..180 ou 0..360 |
| `bbox` | `-48,-25,-44,-21` | Alternativa: `lon_min,lat_min,lon_max,lat_max` |
| `start`, `end` | `2026-12-15T06`, `2026121512`, `2026-12-16` | UTC, intervalo inclusivo |
| `step` | `6` | Pega 1 a cada N passos de tempo |
| `levels` | `850,500` | Níveis em hPa (variáveis `*_6hrPlevPt`) |
| `dry_run` | `true` | Só retorna a estimativa (dimensões e bytes a ler do FTP) |

Se a caixa for menor que a grade (0,1°), a API devolve o ponto de grade mais próximo, o que serve para extrair séries em um ponto.

### Exemplos

```bash
# Temperatura a 2 m, região de SP, primeiras 24 h
curl -OJ "http://localhost:8000/subset/2026121500/tas?bbox=-48,-25,-44,-21&start=2026-12-15T00&end=2026-12-16T00"

# Temperatura em 850 e 500 hPa, um dia, rodada mais recente
curl -OJ "http://localhost:8000/subset/latest/ta?bbox=-50,-25,-40,-15&levels=850,500&start=2026-12-20&end=2026-12-21"

# Estimar antes de baixar
curl "http://localhost:8000/subset/2026121500/pr?bbox=-48,-25,-44,-21&dry_run=true"
```

Em Python, veja `client_example.py`.

## Desempenho: o que pesa é o tempo, não a área

Nos arquivos do Eta cada chunk HDF5 é **um passo de tempo (e um nível) do domínio inteiro** (1 × 1061 × 1806, ~3–4 MB comprimido). Então qualquer recorte, por menor que seja a área, precisa ler um chunk inteiro por tempo/nível pedido:

| Pedido | Lido do FTP | Tempo medido |
|---|---|---|
| `tas`, 25 h, 2°×2° | ~100 MB | ~9 s (inclui abrir o arquivo) |
| `pr`, 73 h, 4°×4° | ~200 MB | ~17 s |
| `tas`, 30 dias inteiros (721 h) | ~2,9 GB | alguns minutos |
| `hus`, 30 dias, 22 níveis | ~13 GB | bloqueado pelo limite |

A primeira consulta a um arquivo lê os metadados e o índice de chunks (3 s para variáveis 1hr, ~20 s para as 4D `6hrPlevPt`); depois fica em cache na memória. Para reduzir o volume use `start`/`end`, `step` e `levels`. Se o CPTEC regravar os arquivos com chunks espaciais menores (por exemplo 24 × 128 × 128), os recortes ficam muito mais baratos sem mudar nada na API.

## Configuração (variáveis de ambiente)

| Variável | Padrão | Descrição |
|---|---|---|
| `ETA_BASE_URL` | `https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/` | Raiz das rodadas |
| `ETA_MODEL_PATH` | `regional/eta` | Subpasta do modelo em cada rodada |
| `ETA_MAX_REMOTE_BYTES` | `3221225472` (3 GiB) | Máximo lido do FTP por requisição (acima disso: HTTP 413) |
| `ETA_CONCURRENCY` | `16` | Requisições Range simultâneas |
| `ETA_BATCH_CHUNKS` | `32` | Chunks por lote (controla memória) |
| `ETA_METADATA_CACHE_SIZE` | `64` | Arquivos com metadados em cache |
| `ETA_LISTING_TTL` | `600` | Segundos de cache das listagens |
| `ETA_OUTPUT_COMPLEVEL` | `4` | Compressão zlib do NetCDF de saída |

A API respeita `HTTPS_PROXY`/`HTTP_PROXY` do ambiente.

## Como funciona

1. `catalog.py` lê a listagem HTML do FTP para achar rodadas e arquivos (`<var>_<tabela>_ETA-...nc`).
2. `reader.py` abre o arquivo remoto com `fsspec` + `h5py`, lê coordenadas, atributos e o índice de chunks (offset e tamanho em bytes de cada bloco).
3. Calcula quais chunks cruzam o recorte, baixa esses intervalos de bytes em paralelo (`cat_ranges`), descomprime (deflate/shuffle/fletcher32) com `zlib`/NumPy e grava só a área pedida num NetCDF4 de saída, lote a lote.
4. Se um arquivo usar um filtro diferente, cai num caminho genérico via `h5py` (mais lento, mesmo resultado).

## Testes

```bash
pip install -r requirements-dev.txt
pytest -q
```

Os testes geram NetCDF sintéticos com o mesmo layout e comparam o recorte com a leitura direta via xarray. Também foi verificado com arquivos reais da rodada 2026121500 (`tas`, `ta` em 850/500 hPa e `orog`): valores e tempos idênticos à leitura direta.

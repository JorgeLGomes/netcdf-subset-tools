"""Configuração via variáveis de ambiente."""
import os

# Raiz do repositório SisMOM no FTP (HTTP) do CPTEC.
BASE_URL = os.getenv(
    "ETA_BASE_URL", "https://ftp.cptec.inpe.br/pesquisa/SisMOM/sismom_forecast/"
).rstrip("/") + "/"

# Caminho do modelo dentro de cada rodada.
MODEL_PATH = os.getenv("ETA_MODEL_PATH", "regional/eta").strip("/") + "/"

# Limite de bytes comprimidos lidos do FTP por requisição (protege o servidor).
# Cada passo de tempo (e nível) de uma variável ocupa ~4 MB no arquivo remoto,
# porque os chunks HDF5 cobrem o domínio inteiro (1 x 1061 x 1806).
MAX_REMOTE_BYTES = int(float(os.getenv("ETA_MAX_REMOTE_BYTES", str(3 * 1024**3))))

# Quantas requisições HTTP Range em paralelo.
CONCURRENCY = int(os.getenv("ETA_CONCURRENCY", "16"))

# Quantos chunks são baixados/descomprimidos por lote (controla o uso de memória).
BATCH_CHUNKS = int(os.getenv("ETA_BATCH_CHUNKS", "32"))

# Quantos arquivos têm metadados/índice de chunks guardados em memória.
METADATA_CACHE_SIZE = int(os.getenv("ETA_METADATA_CACHE_SIZE", "64"))

# Tempo (s) que a listagem de rodadas/variáveis fica em cache.
LISTING_TTL = int(os.getenv("ETA_LISTING_TTL", "600"))

# Nível de compressão zlib do NetCDF de saída (0 = sem compressão).
OUTPUT_COMPLEVEL = int(os.getenv("ETA_OUTPUT_COMPLEVEL", "4"))

HTTP_TIMEOUT = int(os.getenv("ETA_HTTP_TIMEOUT", "120"))

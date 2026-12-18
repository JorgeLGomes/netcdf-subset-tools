"""Exemplo de uso da API: baixa a temperatura a 2 m sobre a região de São Paulo."""
import requests

API = "http://localhost:8000"

params = {
    "bbox": "-48,-25,-44,-21",       # lon_min,lat_min,lon_max,lat_max
    "start": "2026-12-15T00",
    "end": "2026-12-18T00",
    "step": 3,                        # 1 a cada 3 h
}
# estimativa antes de baixar
print(requests.get(f"{API}/subset/2026121500/tas", params={**params, "dry_run": True}).json())

r = requests.get(f"{API}/subset/2026121500/tas", params=params, stream=True, timeout=3600)
r.raise_for_status()
name = r.headers["content-disposition"].split("filename=")[1].strip('"')
with open(name, "wb") as f:
    for block in r.iter_content(1 << 20):
        f.write(block)
print("salvo em", name)

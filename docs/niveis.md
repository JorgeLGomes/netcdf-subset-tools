---
title: "Níveis verticais dos arquivos do SisMOM"
subtitle: "Rodada 2026121500, valores lidos dos próprios arquivos NetCDF"
date: "18 de dezembro de 2026"
lang: pt-BR
---

# Resumo

| Fonte | Coordenada vertical | Unidade | Nº de níveis | Faixa | Arquivos com níveis |
|---|---|---|---|---|---|
| `eta` | `lev` (air_pressure) | hPa | 22 | 1020 a 50 | 8 |
| `besm-atmos` | `lev` (air_pressure) | hPa | 18 | 1000 a 3 | 26 |
| `besm-ocean` | `ct` (Ice thickness category bounds) | meters | 5 | 1e-10 a 1.1 | 1 |
| `besm-ocean` | `z_l` (Depth at cell center) | meters | 50 | 5 a 5316.569 | 4 |
| `mom-regional` | `z_l` (Depth at cell center) | meters | 75 | 1 a 6375 | 4 |

Todas as outras variáveis são de superfície ou de um nível único e não têm dimensão vertical. Para essas, `--levels` não se aplica.

# Eta regional (atmosfera) (`eta`)

## `lev`: air_pressure (hPa), 22 níveis

**Valores, na ordem do arquivo:**

| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|
| 1020 | 1000 | 950 | 925 | 900 | 850 | 800 | 750 |
| 700 | 650 | 600 | 550 | 500 | 450 | 400 | 350 |
| 300 | 250 | 200 | 150 | 100 | 50 |  |  |

Coluna = posição dentro da linha; a linha 1 tem os níveis 1–8, a linha 2 os níveis 9–16, e assim por diante.

**Variáveis com esses níveis:** `hur:6hrPlevPt`, `hus:6hrPlevPt`, `psat:6hrPlevPt`, `ta:6hrPlevPt`, `ua:6hrPlevPt`, `va:6hrPlevPt`, `wap:6hrPlevPt`, `zg:6hrPlevPt`

::: nota
**Solo:** o Eta não tem uma dimensão vertical para o solo. Cada camada é uma variável separada: `stl1` a `stl8` (temperatura do solo) e `swl1` a `swl8` (umidade volumétrica). Os arquivos não informam a profundidade de cada camada.
:::

**Sem dimensão vertical (64):** `agpl:1hr`, `albe:1hr`, `cape:1hr`, `ciint:1hr`, `clh:1hr`, `cll:1hr`, `clm:1hr`, `clt:1hr`, `cwint:1hr`, `hfgs:1hr`, `hfls:1hr`, `hfss:1hr`, `hurs:1hr`, `huss:1hr`, `mntp:1hr`, `mrros:1hr`, `mxtp:1hr`, `orog:fx`, `pr:1hr`, `prc:1hr`, `prge:1hr`, `prsn:1hr`, `ps:1hr`, `psl:1hr`, `quint:1hr`, `qvint:1hr`, `rlds:1hr`, `rlus:1hr`, `rlut:1hr`, `rnsg:1hr`, `rsds:1hr`, `rsus:1hr`, `rsut:1hr`, `sfcWind:1hr`, `sftlf:fx`, `smav:1hr`, `stl1:1hr`, `stl2:1hr`, `stl3:1hr`, `stl4:1hr`, `stl5:1hr`, `stl6:1hr`, `stl7:1hr`, `stl8:1hr`, `swl1:1hr`, `swl2:1hr`, `swl3:1hr`, `swl4:1hr`, `swl5:1hr`, `swl6:1hr`, `swl7:1hr`, `swl8:1hr`, `tas:1hr`, `tauu:1hr`, `tauv:1hr`, `tdps:1hr`, `ts:1hr`, `tsoil:1hr`, `u100m:1hr`, `uas:1hr`, `usoil:1hr`, `v100m:1hr`, `vas:1hr`, `zmla:1hr`

# BESM global — atmosfera (`besm-atmos`)

## `lev`: air_pressure (hPa), 18 níveis

**Valores, na ordem do arquivo:**

| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|
| 1000 | 925 | 850 | 775 | 700 | 500 | 400 | 300 |
| 250 | 200 | 150 | 100 | 70 | 50 | 30 | 20 |
| 10 | 3 |  |  |  |  |  |  |

Coluna = posição dentro da linha; a linha 1 tem os níveis 1–8, a linha 2 os níveis 9–16, e assim por diante.

**Variáveis com esses níveis:** `cvlh:6hrPlevPt`, `cvlh:day`, `cvms:6hrPlevPt`, `cvms:day`, `hur:6hrPlevPt`, `hur:day`, `hus:6hrPlevPt`, `hus:day`, `lwrh:6hrPlevPt`, `lwrh:day`, `swrh:6hrPlevPt`, `swrh:day`, `ta:6hrPlevPt`, `ta:day`, `tke2:6hrPlevPt`, `tke2:day`, `ua:6hrPlevPt`, `ua:day`, `va:6hrPlevPt`, `va:day`, `vdcc:6hrPlevPt`, `vdcc:day`, `wap:6hrPlevPt`, `wap:day`, `zg:6hrPlevPt`, `zg:day`

::: nota
As tabelas `6hrPlev` e `day` de variáveis de superfície (por exemplo `tas`, `pr`, `psl`) não têm níveis. Os níveis de pressão só existem em `6hrPlevPt` e nas variáveis 3D de `day`. O BESM **não** tem 950 nem 600 hPa, mas tem 775 hPa e níveis de estratosfera até 3 hPa.
:::

**Sem dimensão vertical (94):** `amdl:6hrPlev`, `amdl:day`, `amsl:6hrPlev`, `amsl:day`, `clt:6hrPlev`, `clt:day`, `d100:6hrPlev`, `d100:day`, `evspsbl:6hrPlev`, `evspsbl:day`, `hfls:6hrPlev`, `hfls:day`, `hfss:6hrPlev`, `hfss:day`, `hurs:6hrPlev`, `hurs:day`, `huss:6hrPlev`, `huss:day`, `mrro:6hrPlev`, `mrro:day`, `nlwb:6hrPlev`, `nlwb:day`, `ocas:6hrPlev`, `ocas:day`, `orog:fx`, `pitp:6hrPlev`, `pitp:day`, `pr:6hrPlev`, `pr:day`, `prc:6hrPlev`, `prc:day`, `prsn:6hrPlev`, `prsn:day`, `prw:6hrPlev`, `prw:day`, `ps:6hrPlev`, `ps:day`, `psl:6hrPlev`, `psl:day`, `rlds:6hrPlev`, `rlds:day`, `rldscs:6hrPlev`, `rldscs:day`, `rlus:6hrPlev`, `rlus:day`, `rlut:6hrPlev`, `rlut:day`, `rlutcs:6hrPlev`, `rlutcs:day`, `rsds:6hrPlev`, `rsds:day`, `rsdscs:6hrPlev`, `rsdscs:day`, `rsdt:6hrPlev`, `rsdt:day`, `rsus:6hrPlev`, `rsus:day`, `rsuscs:6hrPlev`, `rsuscs:day`, `rsut:6hrPlev`, `rsut:day`, `rsutcs:6hrPlev`, `rsutcs:day`, `saea:6hrPlev`, `saea:day`, `sftlf:fx`, `swae:6hrPlev`, `swae:day`, `tas:6hrPlev`, `tas:day`, `tcas:6hrPlev`, `tcas:day`, `tdst:6hrPlev`, `tdst:day`, `tgsc:6hrPlev`, `tgsc:day`, `ts:6hrPlev`, `ts:day`, `uas:6hrPlev`, `uas:day`, `usmt:6hrPlev`, `usmt:day`, `ussl:6hrPlev`, `ussl:day`, `uzds:6hrPlev`, `uzds:day`, `uzrs:6hrPlev`, `uzrs:day`, `vas:6hrPlev`, `vas:day`, `vsmt:6hrPlev`, `vsmt:day`, `w100:6hrPlev`, `w100:day`

# BESM global — oceano e gelo marinho (`besm-ocean`)

## `ct`: Ice thickness category bounds (meters), 5 níveis

**Valores, na ordem do arquivo:**

| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|
| 1e-10 | 0.1 | 0.3 | 0.7 | 1.1 |  |  |  |

Coluna = posição dentro da linha; a linha 1 tem os níveis 1–8, a linha 2 os níveis 9–16, e assim por diante.

**Variáveis com esses níveis:** `cn:SIday`

## `z_l`: Depth at cell center (meters), 50 níveis

**Valores, na ordem do arquivo:**

| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|
| 5 | 15 | 25 | 35 | 45 | 55 | 65 | 75 |
| 85 | 95 | 105 | 115 | 125 | 135 | 145 | 155 |
| 165 | 175 | 185 | 195 | 205 | 215 | 225.14 | 236.542 |
| 251.293 | 271.579 | 299.517 | 337.125 | 386.304 | 448.805 | 526.214 | 619.929 |
| 731.143 | 860.829 | 1009.727 | 1178.336 | 1366.907 | 1575.441 | 1803.686 | 2051.143 |
| 2317.072 | 2600.499 | 2900.233 | 3214.875 | 3542.839 | 3882.374 | 4231.579 | 4588.436 |
| 4950.828 | 5316.569 |  |  |  |  |  |  |

Coluna = posição dentro da linha; a linha 1 tem os níveis 1–8, a linha 2 os níveis 9–16, e assim por diante.

**Variáveis com esses níveis:** `so:Oday`, `thetao:Oday`, `uo:Oday`, `vo:Oday`

::: nota
**`ct` não é profundidade.** Em `cn:SIday` (concentração de gelo), a dimensão `ct` tem eixo Z, mas guarda os limites das **categorias de espessura do gelo** em metros. O script trata essa dimensão como nível, então `--levels 0.3 0.7` escolhe categorias.
:::

**Sem dimensão vertical (23):** `alb:SIday`, `coriolis:Ofx`, `deptho:Ofx`, `evs:Oday`, `ext:SIday`, `hfds:Oday`, `hfls:Oday`, `hfss:Oday`, `lprec:Oday`, `lw:Oday`, `mlotst:Oday`, `pr:Oday`, `prsn:Oday`, `rsntds:Oday`, `sfdsi:Oday`, `sftof:Ofx`, `sithick:SIday`, `tos:Oday`, `wet_c:Ofx`, `wet_u:Ofx`, `wet_v:Ofx`, `wfo:Oday`, `zos:Oday`

# MOM6 regional — oceano (`mom-regional`)

## `z_l`: Depth at cell center (meters), 75 níveis

**Valores, na ordem do arquivo:**

| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|
| 1 | 3 | 5 | 7 | 9.005 | 11.015 | 13.03 | 15.055 |
| 17.095 | 19.16 | 21.255 | 23.385 | 25.56 | 27.795 | 30.1 | 32.49 |
| 34.985 | 37.605 | 40.375 | 43.32 | 46.475 | 49.88 | 53.575 | 57.61 |
| 62.05 | 66.97 | 72.455 | 78.61 | 85.555 | 93.425 | 102.385 | 112.63 |
| 124.385 | 137.91 | 153.51 | 171.535 | 192.38 | 216.495 | 244.385 | 276.605 |
| 313.765 | 356.52 | 405.565 | 461.63 | 525.455 | 597.77 | 679.285 | 770.665 |
| 872.5 | 985.275 | 1109.355 | 1244.97 | 1392.185 | 1550.895 | 1720.835 | 1901.575 |
| 2092.53 | 2292.985 | 2502.125 | 2719.06 | 2942.855 | 3172.565 | 3407.26 | 3646.055 |
| 3888.13 | 4132.75 | 4379.275 | 4627.165 | 4875.98 | 5125.38 | 5375.12 | 5625.03 |
| 5875.005 | 6125 | 6375 |  |  |  |  |  |

Coluna = posição dentro da linha; a linha 1 tem os níveis 1–8, a linha 2 os níveis 9–16, e assim por diante.

**Variáveis com esses níveis:** `so:Ohr`, `thetao:Ohr`, `uo:Ohr`, `vo:Ohr`

**Sem dimensão vertical (12):** `coriolis:Ofx`, `deptho:Ofx`, `sftof:Ofx`, `sos:Oday`, `ssu:Oday`, `ssv:Oday`, `tos:Ohr`, `wet:Ofx`, `wet_c:Ofx`, `wet_u:Ofx`, `wet_v:Ofx`, `zos:Ohr`

# Como consultar pelo script

```bash
# todos os níveis de uma fonte e rodada
python sismom_subset.py -s besm-ocean -r 2026121500 --list-levels

# níveis (e demais metadados) de uma variável
python sismom_subset.py -s eta --var ta --info
```

Para escolher níveis no recorte, use `--levels` (valores exatos) ou `--level-range MIN MAX`. Nos níveis com casas decimais, como os do MOM regional (9,005 m, 11,015 m...), o valor digitado pode diferir em até 0,01 do valor do arquivo. Por isso `--levels 1109.36` encontra o nível 1109,355 m. Para pegar uma faixa de profundidade, `--level-range` costuma ser mais prático.

# -*- coding: utf-8 -*-
"""
Geo Analytics — Arquitetura analítica local para ativos urbanos com dados públicos.

Aplicação Streamlit com ETL, banco SQLite, IA de apoio, upload de bases,
dashboard geográfico e geração de insumos para Power BI.
"""
from __future__ import annotations

import io
import html as html_lib
import json
import math
import os
import platform
import re
import sqlite3
import subprocess
import sys
import time
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests
import streamlit as st

try:
    import pydeck as pdk
except Exception:  # pragma: no cover
    pdk = None

APP_NAME = "Geo Analytics"
APP_VERSION = "1.0"
ROOT = Path(__file__).resolve().parent
# Banco SQLite: no Windows, usar AppData Local evita bloqueios do OneDrive/Desktop sincronizado.
# Para forçar outro local, defina a variável GEO_ANALYTICS_DATA_DIR antes de iniciar o app.
if platform.system().lower().startswith("win"):
    DATA_DIR = Path(os.environ.get("GEO_ANALYTICS_DATA_DIR", Path(os.getenv("LOCALAPPDATA", str(ROOT))) / "GeoAnalytics" / "data"))
else:
    DATA_DIR = Path(os.environ.get("GEO_ANALYTICS_DATA_DIR", ROOT / "data"))
EXPORT_DIR = ROOT / "exports"
PUBLIC_DIR = ROOT / "docs"  # pasta compatível com GitHub Pages
DB_PATH = DATA_DIR / "geo_analytics.db"
DATA_DIR.mkdir(parents=True, exist_ok=True)
EXPORT_DIR.mkdir(parents=True, exist_ok=True)
PUBLIC_DIR.mkdir(parents=True, exist_ok=True)

# --------------------------------------------------------------------------------------
# Utilidades gerais
# --------------------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def safe_slug(text: Any, max_len: int = 64) -> str:
    text = "" if text is None else str(text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    if not text:
        text = "campo_sugerido"
    if text[0].isdigit():
        text = "c_" + text
    return text[:max_len]


def normalize_text(text: Any) -> str:
    text = "" if text is None or pd.isna(text) else str(text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.strip().upper()


def coerce_float(value: Any) -> Optional[float]:
    if value is None or pd.isna(value):
        return None
    try:
        return float(str(value).replace(",", "."))
    except Exception:
        return None


def coerce_float_series(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series.astype(str).str.replace(",", ".", regex=False), errors="coerce")


def shorten(text: Any, limit: int = 120) -> str:
    text = "" if text is None or pd.isna(text) else str(text)
    return text if len(text) <= limit else text[:limit].rstrip() + "..."


def haversine_km(lat1: Any, lon1: Any, lat2: Any, lon2: Any) -> Optional[float]:
    lat1, lon1, lat2, lon2 = map(coerce_float, [lat1, lon1, lat2, lon2])
    if None in [lat1, lon1, lat2, lon2]:
        return None
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def friendly_ai_error(msg: str) -> str:
    low = str(msg).lower()
    if "connection" in low or "refused" in low or "winerror 10061" in low:
        return "❌ Ollama não está rodando. Abra o Ollama Desktop ou clique em 'Iniciar Ollama agora'."
    if "timeout" in low:
        return "⏱️ Ollama demorou demais. O modelo pode estar carregando. Aguarde e tente novamente."
    if "not found" in low or "model" in low and "not" in low:
        return "⚠️ Modelo não encontrado no Ollama. Baixe o modelo recomendado antes de testar."
    return f"Erro na IA: {str(msg)[:220]}"


DEFAULT_HTTP_HEADERS = {
    "User-Agent": "GeoAnalytics/1.0 (+local academic public data app)",
    "Accept": "application/json,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


# Capitais brasileiras — recorte inicial para análise comparativa com dados públicos.
# As coordenadas são centros urbanos aproximados e servem para montar geofences editáveis.
CAPITAIS_BRASIL = [
    {"uf":"AC","municipio":"Rio Branco","codigo_ibge":"1200401","lat":-9.97499,"lon":-67.82430,"raio_km":45},
    {"uf":"AL","municipio":"Maceió","codigo_ibge":"2704302","lat":-9.64985,"lon":-35.70895,"raio_km":45},
    {"uf":"AP","municipio":"Macapá","codigo_ibge":"1600303","lat":0.03493,"lon":-51.06939,"raio_km":45},
    {"uf":"AM","municipio":"Manaus","codigo_ibge":"1302603","lat":-3.11903,"lon":-60.02173,"raio_km":75},
    {"uf":"BA","municipio":"Salvador","codigo_ibge":"2927408","lat":-12.97775,"lon":-38.50163,"raio_km":55},
    {"uf":"CE","municipio":"Fortaleza","codigo_ibge":"2304400","lat":-3.73186,"lon":-38.52667,"raio_km":55},
    {"uf":"DF","municipio":"Brasília","codigo_ibge":"5300108","lat":-15.79389,"lon":-47.88278,"raio_km":80},
    {"uf":"ES","municipio":"Vitória","codigo_ibge":"3205309","lat":-20.31550,"lon":-40.31280,"raio_km":45},
    {"uf":"GO","municipio":"Goiânia","codigo_ibge":"5208707","lat":-16.68689,"lon":-49.26479,"raio_km":60},
    {"uf":"MA","municipio":"São Luís","codigo_ibge":"2111300","lat":-2.53073,"lon":-44.30680,"raio_km":45},
    {"uf":"MT","municipio":"Cuiabá","codigo_ibge":"5103403","lat":-15.60141,"lon":-56.09789,"raio_km":55},
    {"uf":"MS","municipio":"Campo Grande","codigo_ibge":"5002704","lat":-20.46971,"lon":-54.62012,"raio_km":60},
    {"uf":"MG","municipio":"Belo Horizonte","codigo_ibge":"3106200","lat":-19.91668,"lon":-43.93449,"raio_km":55},
    {"uf":"PA","municipio":"Belém","codigo_ibge":"1501402","lat":-1.45583,"lon":-48.50389,"raio_km":50},
    {"uf":"PB","municipio":"João Pessoa","codigo_ibge":"2507507","lat":-7.11509,"lon":-34.86410,"raio_km":45},
    {"uf":"PR","municipio":"Curitiba","codigo_ibge":"4106902","lat":-25.42836,"lon":-49.27325,"raio_km":55},
    {"uf":"PE","municipio":"Recife","codigo_ibge":"2611606","lat":-8.04756,"lon":-34.87700,"raio_km":50},
    {"uf":"PI","municipio":"Teresina","codigo_ibge":"2211001","lat":-5.08921,"lon":-42.80163,"raio_km":55},
    {"uf":"RJ","municipio":"Rio de Janeiro","codigo_ibge":"3304557","lat":-22.90685,"lon":-43.17290,"raio_km":65},
    {"uf":"RN","municipio":"Natal","codigo_ibge":"2408102","lat":-5.79448,"lon":-35.21100,"raio_km":45},
    {"uf":"RS","municipio":"Porto Alegre","codigo_ibge":"4314902","lat":-30.03465,"lon":-51.21766,"raio_km":55},
    {"uf":"RO","municipio":"Porto Velho","codigo_ibge":"1100205","lat":-8.76077,"lon":-63.89990,"raio_km":65},
    {"uf":"RR","municipio":"Boa Vista","codigo_ibge":"1400100","lat":2.81954,"lon":-60.67140,"raio_km":45},
    {"uf":"SC","municipio":"Florianópolis","codigo_ibge":"4205407","lat":-27.59487,"lon":-48.54822,"raio_km":45},
    {"uf":"SP","municipio":"São Paulo","codigo_ibge":"3550308","lat":-23.55052,"lon":-46.63331,"raio_km":75},
    {"uf":"SE","municipio":"Aracaju","codigo_ibge":"2800308","lat":-10.94725,"lon":-37.07308,"raio_km":45},
    {"uf":"TO","municipio":"Palmas","codigo_ibge":"1721000","lat":-10.24909,"lon":-48.32429,"raio_km":55},
]
CAPITAIS_LABELS = [f"{c['municipio']} - {c['uf']}" for c in CAPITAIS_BRASIL]

def capital_by_label(label: str) -> dict:
    for c in CAPITAIS_BRASIL:
        if f"{c['municipio']} - {c['uf']}" == label:
            return c
    return CAPITAIS_BRASIL[9]  # São Luís

def geo_from_capital(c: dict) -> Dict[str, float]:
    # 1 grau de latitude ~= 111 km; longitude ajustada pelo cosseno da latitude.
    lat = float(c['lat']); lon = float(c['lon']); raio = float(c.get('raio_km', 55))
    dlat = max(0.25, raio / 111.0)
    dlon = max(0.25, raio / max(60.0, 111.0 * abs(math.cos(math.radians(lat)))))
    return {"centro_lat": lat, "centro_lon": lon, "bbox_s": lat-dlat, "bbox_w": lon-dlon, "bbox_n": lat+dlat, "bbox_e": lon+dlon, "raio_km": raio}


def request_json(url: str, timeout: int = 40, **kwargs) -> Tuple[bool, Any, str]:
    try:
        headers = kwargs.pop("headers", DEFAULT_HTTP_HEADERS)
        r = requests.get(url, timeout=timeout, headers=headers, **kwargs)
        if r.status_code >= 400:
            return False, None, f"HTTP {r.status_code}: {r.text[:200]}"
        return True, r.json(), "ok"
    except Exception as e:
        return False, None, str(e)


def request_text(url: str, timeout: int = 40, **kwargs) -> Tuple[bool, str, str]:
    try:
        headers = kwargs.pop("headers", DEFAULT_HTTP_HEADERS)
        r = requests.get(url, timeout=timeout, headers=headers, **kwargs)
        if r.status_code >= 400:
            return False, "", f"HTTP {r.status_code}: {r.text[:200]}"
        return True, r.text, "ok"
    except Exception as e:
        return False, "", str(e)

# --------------------------------------------------------------------------------------
# Banco SQLite
# --------------------------------------------------------------------------------------

def conn() -> sqlite3.Connection:
    # timeout/busy_timeout reduz erro "database is locked" em reruns do Streamlit.
    # WAL melhora leitura simultânea enquanto o ETL grava tabelas.
    c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    c.execute("PRAGMA busy_timeout=30000")
    try:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.OperationalError:
        # Se outro processo estiver inicializando o banco, não derruba o app.
        pass
    c.execute("PRAGMA foreign_keys=ON")
    return c


def init_db() -> None:
    with conn() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                area TEXT,
                acao TEXT,
                detalhe TEXT
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS api_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                tipo TEXT NOT NULL,
                url TEXT,
                parametros_json TEXT,
                ativa INTEGER DEFAULT 1,
                observacao TEXT,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS api_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                api_nome TEXT,
                status TEXT,
                linhas INTEGER,
                tabela_destino TEXT,
                mensagem TEXT
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_settings (
                id INTEGER PRIMARY KEY CHECK (id=1),
                provider TEXT DEFAULT 'rules',
                enabled INTEGER DEFAULT 0,
                autostart_ollama INTEGER DEFAULT 0,
                endpoint TEXT DEFAULT 'http://localhost:11434/api/generate',
                model TEXT DEFAULT 'llama3.2:1b',
                temperature REAL DEFAULT 0.1,
                system_prompt TEXT,
                updated_at TEXT
            )
            """
        )
        c.execute(
            """
            INSERT OR IGNORE INTO ai_settings
            (id, provider, enabled, autostart_ollama, endpoint, model, temperature, system_prompt, updated_at)
            VALUES (1, 'rules', 0, 0, 'http://localhost:11434/api/generate', 'llama3.2:1b', 0.1,
            'Você é um agente de apoio à governança de dados urbanos. Sugira campos, padronizações e intervenções preliminares. Nunca substitua validação humana ou norma técnica.', ?)
            """,
            (now_iso(),),
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_suggested_columns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                texto_usuario TEXT,
                nome_coluna TEXT,
                tabela_alvo TEXT,
                descricao TEXT,
                tipo_dado TEXT,
                regra_formula TEXT,
                fonte_sugerida TEXT,
                status TEXT DEFAULT 'sugerida',
                origem TEXT DEFAULT 'regras'
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_materialized_columns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                nome_coluna TEXT,
                tabela_alvo TEXT,
                descricao TEXT,
                tipo_dado TEXT,
                origem TEXT,
                linhas_afetadas INTEGER
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS uploaded_datasets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                nome_original TEXT,
                tabela_destino TEXT,
                linhas INTEGER,
                colunas INTEGER,
                latitude_col TEXT,
                longitude_col TEXT,
                ingerido_como_ativo INTEGER DEFAULT 0
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS expert_validations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                perfil TEXT,
                instituicao TEXT,
                utilidade INTEGER,
                clareza INTEGER,
                rastreabilidade INTEGER,
                aplicabilidade INTEGER,
                confiabilidade INTEGER,
                observacao TEXT
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS validation_protocol (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                criterio TEXT,
                como_avaliar TEXT,
                evidencia_gerada TEXT,
                status TEXT
            )
            """
        )
    ensure_default_api_sources()


def log_event(area: str, acao: str, detalhe: str = "") -> None:
    with conn() as c:
        c.execute("INSERT INTO events (ts, area, acao, detalhe) VALUES (?, ?, ?, ?)", (now_iso(), area, acao, detalhe))


def table_exists(name: str) -> bool:
    with conn() as c:
        q = c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        return q is not None


def list_tables() -> pd.DataFrame:
    with conn() as c:
        df = pd.read_sql_query(
            "SELECT name AS tabela FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name",
            c,
        )
    return df


def read_table(name: str, limit: Optional[int] = None) -> pd.DataFrame:
    if not table_exists(name):
        return pd.DataFrame()
    sql = f"SELECT * FROM {name}"
    if limit:
        sql += f" LIMIT {int(limit)}"
    with conn() as c:
        return pd.read_sql_query(sql, c)


def write_table(name: str, df: pd.DataFrame, if_exists: str = "replace") -> None:
    with conn() as c:
        df.to_sql(name, c, if_exists=if_exists, index=False)


def append_api_run(api_nome: str, status: str, linhas: int, tabela: str, msg: str) -> None:
    with conn() as c:
        c.execute(
            "INSERT INTO api_runs (ts, api_nome, status, linhas, tabela_destino, mensagem) VALUES (?, ?, ?, ?, ?, ?)",
            (now_iso(), api_nome, status, int(linhas), tabela, msg),
        )


def ensure_default_api_sources() -> None:
    defaults = [
        ("IBGE Localidades", "ibge_municipios", "https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios", "{}", 1, "Municípios oficiais do estado"),
        ("OpenStreetMap Overpass", "osm_ativos", "https://overpass-api.de/api/interpreter", "{}", 1, "Ativos urbanos por bounding box"),
        ("PRF Dados Abertos", "prf_acidentes", "https://www.gov.br/prf/pt-br/acesso-a-informacao/dados-abertos/dados-abertos-da-prf", "{}", 1, "Acidentes públicos; em modo publicação não usa fallback demonstrativo"),
        ("ANEEL Tarifas", "aneel_tarifas", "https://dadosabertos.aneel.gov.br/dataset/tarifas-distribuidoras-energia-eletrica", "{}", 1, "Referência tarifária e energética"),
        ("Dados.gov.br", "dados_gov", "https://dados.gov.br/dados/api/publico/conjuntos-dados", "{}", 0, "Descoberta de bases públicas"),
    ]
    with conn() as c:
        count = c.execute("SELECT COUNT(*) FROM api_sources").fetchone()[0]
        if count == 0:
            for d in defaults:
                c.execute(
                    "INSERT INTO api_sources (nome, tipo, url, parametros_json, ativa, observacao, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (*d, now_iso(), now_iso()),
                )
            # Registrar evento na mesma conexão evita lock por escrita aninhada.
            c.execute(
                "INSERT INTO events (ts, area, acao, detalhe) VALUES (?, ?, ?, ?)",
                (now_iso(), "setup", "apis_padrao", "APIs públicas padrão cadastradas"),
            )

# --------------------------------------------------------------------------------------
# Recorte geográfico e parâmetros
# --------------------------------------------------------------------------------------

def geo_profile_for(uf: str, municipio: str) -> Dict[str, float]:
    uf = (uf or "MA").upper()
    mun = normalize_text(municipio)
    for c in CAPITAIS_BRASIL:
        if c["uf"] == uf and normalize_text(c["municipio"]) in mun:
            return geo_from_capital(c)
    if uf == "MA" and "SAO LUIS" in mun:
        return geo_from_capital(capital_by_label("São Luís - MA"))
    # fallback: Brasília como centro nacional editável
    return geo_from_capital(capital_by_label("Brasília - DF"))


def get_geo_state(uf: str, municipio: str) -> Dict[str, float]:
    key = f"geo_{uf}_{safe_slug(municipio)}"
    if key not in st.session_state:
        st.session_state[key] = geo_profile_for(uf, municipio)
    return st.session_state[key]


def validate_geo(df: pd.DataFrame, geo: Dict[str, float], filter_out: bool = True) -> pd.DataFrame:
    if df.empty or not {"latitude", "longitude"}.issubset(df.columns):
        return df
    out = df.copy()
    out["latitude"] = coerce_float_series(out["latitude"])
    out["longitude"] = coerce_float_series(out["longitude"])
    out["distancia_centro_km"] = out.apply(lambda r: haversine_km(r["latitude"], r["longitude"], geo["centro_lat"], geo["centro_lon"]), axis=1)
    out["dentro_bbox"] = (
        out["latitude"].between(geo["bbox_s"], geo["bbox_n"], inclusive="both")
        & out["longitude"].between(geo["bbox_w"], geo["bbox_e"], inclusive="both")
    )
    out["dentro_raio"] = out["distancia_centro_km"].fillna(99999) <= geo["raio_km"]
    out["dentro_area_estudo"] = out["dentro_bbox"] & out["dentro_raio"]
    out["validacao_geografica"] = out["dentro_area_estudo"].map({True: "OK", False: "FORA_DA_AREA"})
    out["motivo_validacao_geografica"] = out.apply(
        lambda r: "Dentro do recorte" if r["dentro_area_estudo"] else f"Fora do recorte geográfico; distância centro={r.get('distancia_centro_km', 0):.1f} km",
        axis=1,
    )
    if filter_out:
        out = out[out["dentro_area_estudo"]].copy()
    return out

# --------------------------------------------------------------------------------------
# ETL público
# --------------------------------------------------------------------------------------

def collect_ibge_municipios(uf: str) -> Tuple[pd.DataFrame, str]:
    url = f"https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios"
    ok, data, msg = request_json(url, timeout=35)
    if not ok:
        demo = pd.DataFrame([{"cod_municipio_ibge": None, "municipio": "São Luís", "uf": uf, "fonte": "Fallback"}])
        return demo, f"Fallback IBGE: {msg}"
    df = pd.json_normalize(data)
    out = pd.DataFrame()
    out["cod_municipio_ibge"] = df.get("id")
    out["municipio"] = df.get("nome")
    out["uf"] = uf
    out["fonte"] = "IBGE Localidades"
    return out, "IBGE coletado com sucesso"


def overpass_query_for_bbox(geo: Dict[str, float]) -> str:
    s, w, n, e = geo["bbox_s"], geo["bbox_w"], geo["bbox_n"], geo["bbox_e"]
    # Consulta por BBOX evita homônimos de cidade e traz mais dados reais.
    # Inclui semáforos, iluminação pública, pontos de ônibus, abrigos, bancos e equipamentos urbanos.
    return f"""
    [out:json][timeout:90];
    (
      node["highway"="traffic_signals"]({s},{w},{n},{e});
      way["highway"="traffic_signals"]({s},{w},{n},{e});
      node["highway"="street_lamp"]({s},{w},{n},{e});
      node["man_made"="street_lamp"]({s},{w},{n},{e});
      node["highway"="bus_stop"]({s},{w},{n},{e});
      node["public_transport"="platform"]({s},{w},{n},{e});
      node["amenity"="bench"]({s},{w},{n},{e});
      node["amenity"="shelter"]({s},{w},{n},{e});
      node["amenity"="bicycle_parking"]({s},{w},{n},{e});
    );
    out center 5000;
    """


def overpass_fetch_json(query: str) -> Tuple[bool, Dict[str, Any], str]:
    endpoints = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.openstreetmap.ru/api/interpreter",
    ]
    last_msg = ""
    for url in endpoints:
        try:
            # POST evita erro 406/URL longa em alguns servidores Overpass.
            r = requests.post(
                url,
                data={"data": query},
                timeout=120,
                headers={
                    "User-Agent": "GeoAnalytics/1.0 (+academic public data app)",
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                },
            )
            if r.status_code < 400:
                return True, r.json(), f"Overpass OK em {url}"
            last_msg = f"{url} => HTTP {r.status_code}: {r.text[:160]}"
        except Exception as e:
            last_msg = f"{url} => {e}"
    return False, {}, last_msg


def collect_osm_ativos(uf: str, municipio: str, geo: Dict[str, float], allow_demo: bool = False) -> Tuple[pd.DataFrame, str]:
    query = overpass_query_for_bbox(geo)
    ok, data, msg = overpass_fetch_json(query)
    if not ok:
        log_event("etl", "osm_overpass_fail", msg)
        if allow_demo:
            return demo_ativos(uf, municipio, geo), f"Fallback OSM: {msg}"
        return pd.DataFrame(columns=["id_ativo","municipio","uf","tipo_ativo","nome_ativo","latitude","longitude","fonte","osm_id","osm_type","tags_json"]), f"OSM indisponível ou sem resposta real: {msg}"
    rows = []
    for el in data.get("elements", []):
        tags = el.get("tags", {}) or {}
        lat = el.get("lat")
        lon = el.get("lon")
        if (lat is None or lon is None) and isinstance(el.get("center"), dict):
            lat = el["center"].get("lat")
            lon = el["center"].get("lon")
        if lat is None or lon is None:
            continue

        tipo = "mobiliario_urbano"
        if tags.get("highway") == "traffic_signals":
            tipo = "semaforo"
        elif tags.get("highway") == "street_lamp" or tags.get("man_made") == "street_lamp":
            tipo = "iluminacao_publica"
        elif tags.get("highway") == "bus_stop" or tags.get("public_transport") == "platform":
            tipo = "ponto_onibus"
        elif tags.get("amenity") in ["shelter", "bench", "bicycle_parking"]:
            tipo = "mobiliario_urbano"

        rows.append(
            {
                "id_ativo": f"OSM-{el.get('type','node')}-{el.get('id')}",
                "municipio": municipio,
                "uf": uf,
                "tipo_ativo": tipo,
                "nome_ativo": tags.get("name") or tags.get("highway") or tags.get("amenity") or tags.get("man_made") or tipo,
                "latitude": lat,
                "longitude": lon,
                "fonte": "OpenStreetMap Overpass",
                "osm_id": el.get("id"),
                "osm_type": el.get("type"),
                "tags_json": json.dumps(tags, ensure_ascii=False),
            }
        )

    df = pd.DataFrame(rows)
    if df.empty:
        if allow_demo:
            return demo_ativos(uf, municipio, geo), "OSM sem retorno no recorte; dados demonstrativos criados"
        return df, "OSM sem retorno real no recorte configurado"
    df = validate_geo(df, geo, filter_out=True)
    if df.empty:
        if allow_demo:
            return demo_ativos(uf, municipio, geo), "OSM retornou dados, mas todos fora do Geo Guard; fallback demonstrativo"
        return df, "OSM retornou dados, mas todos foram bloqueados pelo Geo Guard"
    # Remover duplicidade espacial simples
    df = df.drop_duplicates(subset=["id_ativo"]).reset_index(drop=True)
    return df, f"OSM coletado: {len(df)} ativos reais dentro do recorte. {msg}"

def demo_ativos(uf: str, municipio: str, geo: Dict[str, float]) -> pd.DataFrame:
    base = [
        ("SEM-001", "semaforo", "Semáforo demonstrativo - eixo central", 0.000, 0.000),
        ("SEM-002", "semaforo", "Semáforo demonstrativo - avenida principal", 0.012, -0.010),
        ("SEM-003", "semaforo", "Semáforo demonstrativo - cruzamento crítico", -0.014, 0.015),
        ("LUM-001", "iluminacao_publica", "Ponto de iluminação demonstrativo", 0.020, 0.005),
        ("MOB-001", "ponto_onibus", "Ponto de ônibus demonstrativo", -0.018, -0.018),
    ]
    rows = []
    for id_, tipo, nome, dlat, dlon in base:
        rows.append(
            {
                "id_ativo": id_,
                "municipio": municipio,
                "uf": uf,
                "tipo_ativo": tipo,
                "nome_ativo": nome,
                "latitude": geo["centro_lat"] + dlat,
                "longitude": geo["centro_lon"] + dlon,
                "fonte": "Fallback demonstrativo",
                "osm_id": None,
                "tags_json": "{}",
            }
        )
    return validate_geo(pd.DataFrame(rows), geo, filter_out=False)


def discover_prf_file_url(ano: int) -> Tuple[Optional[str], str]:
    """
    Descobre o link da PRF usando o texto ao redor do hyperlink.
    A página oficial usa links do Google Drive; o ano e "Acidentes" ficam no texto,
    não necessariamente na URL. Por isso a busca antiga por ano dentro do href falhava.
    """
    url = "https://www.gov.br/prf/pt-br/acesso-a-informacao/dados-abertos/dados-abertos-da-prf"
    ok, html, msg = request_text(url, timeout=45)
    if not ok:
        return None, f"Falha ao acessar página PRF: {msg}"

    html_flat = re.sub(r"\s+", " ", html)

    # 1) Preferência: ano + agrupados por ocorrência
    patterns = [
        rf"Documento\s+CSV\s+de\s+Acidentes\s+{ano}\s*\(Agrupados\s+por\s+ocorr[eê]ncia\).*?<a[^>]+href=[\"']([^\"']+)[\"']",
        rf"Documento\s+CSV\s+de\s+Acidentes\s+{ano}.*?<a[^>]+href=[\"']([^\"']+)[\"']",
    ]
    for pat in patterns:
        m = re.search(pat, html_flat, flags=re.I)
        if m:
            h = m.group(1)
            if h.startswith("/"):
                h = "https://www.gov.br" + h
            return h, "URL PRF localizada por texto do portal oficial"

    # 2) Fallback: olhar o trecho anterior de cada href, porque o texto pode estar separado do anchor.
    hrefs = list(re.finditer(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>", html_flat, flags=re.I))
    candidates = []
    for m in hrefs:
        h = m.group(1)
        context = html_flat[max(0, m.start() - 450):m.end() + 80]
        context_norm = normalize_text(re.sub("<[^>]+>", " ", context))
        if str(ano) in context_norm and "ACIDENT" in context_norm:
            score = 0
            if "OCORRENCIA" in context_norm:
                score += 10
            if "PESSOA" in context_norm:
                score -= 2
            candidates.append((score, h))
    if candidates:
        candidates.sort(reverse=True)
        h = candidates[0][1]
        if h.startswith("/"):
            h = "https://www.gov.br" + h
        return h, "URL PRF localizada por contexto do hyperlink"

    return None, "URL PRF não localizada via descoberta automática. Cadastre a URL direta da base se necessário."

def google_drive_file_id(url: str) -> Optional[str]:
    m = re.search(r"/file/d/([^/]+)/", url)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([^&]+)", url)
    if m:
        return m.group(1)
    return None


def download_bytes(url: str, timeout: int = 180) -> bytes:
    # Suporte a links públicos do Google Drive usados pela PRF.
    fid = google_drive_file_id(url)
    if fid:
        session = requests.Session()
        dl = "https://drive.google.com/uc"
        params = {"export": "download", "id": fid}
        r = session.get(dl, params=params, timeout=timeout, headers=DEFAULT_HTTP_HEADERS)
        # Google Drive pode exigir token de confirmação em arquivos maiores.
        token = None
        for k, v in r.cookies.items():
            if k.startswith("download_warning"):
                token = v
                break
        if token:
            params["confirm"] = token
            r = session.get(dl, params=params, timeout=timeout, headers=DEFAULT_HTTP_HEADERS)
        r.raise_for_status()
        return r.content

    r = requests.get(url, timeout=timeout, headers=DEFAULT_HTTP_HEADERS)
    r.raise_for_status()
    return r.content


def read_csv_or_zip(url: str) -> pd.DataFrame:
    content = download_bytes(url)
    if url.lower().endswith(".zip") or content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            csvs = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if not csvs:
                return pd.DataFrame()
            # Preferir arquivo de ocorrência quando houver mais de um.
            csvs_sorted = sorted(csvs, key=lambda n: (0 if "datatran" in n.lower() or "ocorr" in n.lower() else 1, n))
            with z.open(csvs_sorted[0]) as f:
                return pd.read_csv(f, sep=";", encoding="latin1", low_memory=False)
    df = pd.read_csv(io.BytesIO(content), sep=";", encoding="latin1", low_memory=False)
    if len(df.columns) == 1:
        df = pd.read_csv(io.BytesIO(content), sep=",", encoding="utf-8", low_memory=False)
    return df

def empty_prf_df() -> pd.DataFrame:
    return pd.DataFrame(columns=["id_acidente","ano","uf","municipio","latitude","longitude","mortos","feridos","tipo_acidente","fonte","url_fonte","status_fonte"])

def collect_prf_acidentes(uf: str, municipio: str, ano: int, geo: Dict[str, float], allow_demo: bool = False) -> Tuple[pd.DataFrame, str]:
    url, msg = discover_prf_file_url(ano)
    if not url:
        log_event("etl", "prf_discovery_fail", msg)
        if allow_demo:
            demo = demo_acidentes(uf, municipio, ano, geo); demo["status_fonte"] = "fallback_demonstrativo"
            return demo, msg + " Usando base demonstrativa auditável."
        return empty_prf_df(), msg + " Nenhum dado demonstrativo foi usado porque o modo publicação está ativo."
    try:
        df = read_csv_or_zip(url)
        if df.empty:
            if allow_demo:
                demo = demo_acidentes(uf, municipio, ano, geo); demo["status_fonte"] = "fallback_demonstrativo"
                return demo, "PRF sem linhas; fallback demonstrativo"
            return empty_prf_df(), "PRF retornou arquivo sem linhas no recorte; sem fallback no modo publicação"
        df.columns = [safe_slug(c, 80) for c in df.columns]
        if "uf" in df.columns:
            df = df[df["uf"].astype(str).str.upper() == uf.upper()].copy()
        if "municipio" in df.columns:
            df = df[df["municipio"].map(normalize_text).str.contains(normalize_text(municipio).split()[0], na=False)].copy()
        lat_col = "latitude" if "latitude" in df.columns else None
        lon_col = "longitude" if "longitude" in df.columns else None
        if not lat_col or not lon_col or df.empty:
            if allow_demo:
                demo = demo_acidentes(uf, municipio, ano, geo); demo["status_fonte"] = "fallback_demonstrativo"
                return demo, "PRF sem coordenadas no recorte; fallback demonstrativo"
            return empty_prf_df(), "PRF sem coordenadas ou sem registros no recorte; sem fallback no modo publicação"
        out = pd.DataFrame()
        out["id_acidente"] = range(1, len(df) + 1)
        out["ano"] = ano
        out["uf"] = uf
        out["municipio"] = municipio
        out["latitude"] = coerce_float_series(df[lat_col])
        out["longitude"] = coerce_float_series(df[lon_col])
        out["mortos"] = pd.to_numeric(df.get("mortos", 0), errors="coerce").fillna(0)
        if "feridos" in df.columns:
            out["feridos"] = pd.to_numeric(df["feridos"], errors="coerce").fillna(0)
        else:
            out["feridos"] = pd.to_numeric(df.get("feridos_leves", 0), errors="coerce").fillna(0) + pd.to_numeric(df.get("feridos_graves", 0), errors="coerce").fillna(0)
        out["tipo_acidente"] = df.get("tipo_acidente", "Não informado")
        out["fonte"] = "PRF Dados Abertos"
        out["url_fonte"] = url
        out["status_fonte"] = "real_prf"
        out = out.dropna(subset=["latitude", "longitude"])
        out = validate_geo(out, geo, filter_out=True)
        if out.empty:
            if allow_demo:
                demo = demo_acidentes(uf, municipio, ano, geo); demo["status_fonte"] = "fallback_demonstrativo"
                return demo, "PRF sem acidentes dentro do geo guard; fallback demonstrativo"
            return empty_prf_df(), "PRF real localizada, mas sem acidentes dentro do Geo Guard; sem fallback no modo publicação"
        return out, f"PRF coletada: {len(out)} registros reais dentro do recorte"
    except Exception as e:
        log_event("etl", "prf_download_error", str(e))
        if allow_demo:
            demo = demo_acidentes(uf, municipio, ano, geo); demo["status_fonte"] = "fallback_demonstrativo"
            return demo, f"Fallback PRF: {e}"
        return empty_prf_df(), f"PRF falhou sem fallback no modo publicação: {e}"


def demo_acidentes(uf: str, municipio: str, ano: int, geo: Dict[str, float]) -> pd.DataFrame:
    rows = []
    offsets = [(0.000, 0.000, 5, 0), (0.012, -0.010, 2, 0), (-0.014, 0.015, 8, 1), (0.020, 0.005, 1, 0), (-0.018, -0.018, 3, 0)]
    idx = 1
    for dlat, dlon, qtd, mortos in offsets:
        for i in range(qtd):
            rows.append(
                {
                    "id_acidente": idx,
                    "ano": ano,
                    "uf": uf,
                    "municipio": municipio,
                    "latitude": geo["centro_lat"] + dlat + (i * 0.0004),
                    "longitude": geo["centro_lon"] + dlon - (i * 0.0003),
                    "mortos": 1 if i == 0 and mortos else 0,
                    "feridos": 1 if i % 2 == 0 else 0,
                    "tipo_acidente": "Demonstração",
                    "fonte": "Fallback demonstrativo",
                    "url_fonte": "Gerado localmente",
                    "status_fonte": "fallback_demonstrativo",
                }
            )
            idx += 1
    return validate_geo(pd.DataFrame(rows), geo, filter_out=False)


def collect_aneel_tarifas(uf: str, municipio: str, tarifa_padrao: float) -> Tuple[pd.DataFrame, str]:
    df = pd.DataFrame(
        [
            {
                "uf": uf,
                "municipio": municipio,
                "classe": "Poder Público / Iluminação / Sinalização",
                "tarifa_r_kwh": tarifa_padrao,
                "fonte": "ANEEL Dados Abertos / premissa local",
                "observacao": "Valor padrão editável. Substituir por tarifa local quando disponível.",
            }
        ]
    )
    return df, "Tabela tarifária padrão criada para simulação"


def collect_dados_gov() -> Tuple[pd.DataFrame, str]:
    # Catálogo mínimo para descoberta; não baixa todos os datasets para evitar lentidão.
    df = pd.DataFrame(
        [
            {"tema": "mobilidade", "consulta_sugerida": "trânsito semáforos acidentes mobilidade urbana", "fonte": "dados.gov.br"},
            {"tema": "energia", "consulta_sugerida": "tarifa energia iluminação pública", "fonte": "dados.gov.br"},
            {"tema": "contratos", "consulta_sugerida": "contratos manutenção semafórica iluminação", "fonte": "dados.gov.br"},
        ]
    )
    return df, "Catálogo de descoberta criado"




def capital_rows_df() -> pd.DataFrame:
    return pd.DataFrame([{
        "cod_municipio_ibge": c["codigo_ibge"],
        "municipio": c["municipio"],
        "uf": c["uf"],
        "capital": 1,
        "latitude_centro": c["lat"],
        "longitude_centro": c["lon"],
        "raio_km": c.get("raio_km", 55),
        "fonte": "Lista oficial de capitais parametrizada no Geo Analytics"
    } for c in CAPITAIS_BRASIL])


def collect_osm_capitais(params: Dict[str, Any]) -> Tuple[pd.DataFrame, str]:
    """Coleta OSM para todas as capitais brasileiras com geofence próprio por capital.
    Mantém somente dados reais retornados pelo Overpass; não cria fallback.
    """
    rows = []
    errors = []
    limite = int(params.get("limite_capitais", len(CAPITAIS_BRASIL)) or len(CAPITAIS_BRASIL))
    selecionadas = CAPITAIS_BRASIL[:max(1, min(limite, len(CAPITAIS_BRASIL)))]
    progress = st.progress(0, text="Coletando ativos OSM nas capitais...") if 'st' in globals() else None
    for i, cap in enumerate(selecionadas, start=1):
        geo_cap = geo_from_capital(cap)
        try:
            df, msg = collect_osm_ativos(cap["uf"], cap["municipio"], geo_cap, allow_demo=False)
            if not df.empty:
                df["cod_municipio_ibge"] = cap["codigo_ibge"]
                df["capital"] = 1
                rows.append(df)
            else:
                errors.append(f"{cap['municipio']}/{cap['uf']}: sem retorno real")
            log_event("etl", "osm_capital", f"{cap['municipio']}/{cap['uf']}: {msg}")
        except Exception as e:
            errors.append(f"{cap['municipio']}/{cap['uf']}: {e}")
            log_event("etl", "osm_capital_error", f"{cap['municipio']}/{cap['uf']}: {e}")
        if progress:
            progress.progress(i / len(selecionadas), text=f"OSM capitais: {i}/{len(selecionadas)}")
        time.sleep(0.7)  # reduz risco de bloqueio pelo Overpass
    if rows:
        out = pd.concat(rows, ignore_index=True).drop_duplicates(subset=["id_ativo"])
    else:
        out = pd.DataFrame(columns=["id_ativo","municipio","uf","tipo_ativo","nome_ativo","latitude","longitude","fonte","osm_id","osm_type","tags_json","cod_municipio_ibge","capital"])
    msg = f"Capitais OSM coletadas: {len(out)} ativos reais em {len(selecionadas)} capitais. Falhas/sem retorno: {len(errors)}"
    if errors:
        msg += " | " + "; ".join(errors[:8])
    return out, msg


def collect_prf_capitais(ano: int) -> Tuple[pd.DataFrame, str]:
    """Coleta PRF real uma vez e filtra municípios que são capitais.
    PRF é fonte complementar porque cobre rodovias federais, não todo trânsito urbano.
    """
    url, msg = discover_prf_file_url(ano)
    if not url:
        log_event("etl", "prf_capitais_discovery_fail", msg)
        return empty_prf_df(), msg + " Sem fallback no modo científico."
    try:
        df = read_csv_or_zip(url)
        if df.empty:
            return empty_prf_df(), "PRF retornou arquivo sem linhas"
        df.columns = [safe_slug(c, 80) for c in df.columns]
        caps_norm = {normalize_text(c["municipio"]): c for c in CAPITAIS_BRASIL}
        if "municipio" not in df.columns:
            return empty_prf_df(), "PRF sem coluna município"
        df["municipio_norm"] = df["municipio"].map(normalize_text)
        df = df[df["municipio_norm"].isin(caps_norm.keys())].copy()
        if df.empty:
            return empty_prf_df(), "PRF localizada, mas sem registros nas capitais no ano selecionado"
        lat_col = "latitude" if "latitude" in df.columns else None
        lon_col = "longitude" if "longitude" in df.columns else None
        if not lat_col or not lon_col:
            return empty_prf_df(), "PRF sem coordenadas latitude/longitude"
        out = pd.DataFrame()
        out["id_acidente"] = range(1, len(df)+1)
        out["ano"] = ano
        out["uf"] = df.get("uf", "").astype(str).str.upper() if "uf" in df.columns else df["municipio_norm"].map(lambda x: caps_norm[x]["uf"])
        out["municipio"] = df["municipio_norm"].map(lambda x: caps_norm[x]["municipio"])
        out["latitude"] = coerce_float_series(df[lat_col])
        out["longitude"] = coerce_float_series(df[lon_col])
        out["mortos"] = pd.to_numeric(df.get("mortos", 0), errors="coerce").fillna(0)
        if "feridos" in df.columns:
            out["feridos"] = pd.to_numeric(df["feridos"], errors="coerce").fillna(0)
        else:
            out["feridos"] = pd.to_numeric(df.get("feridos_leves", 0), errors="coerce").fillna(0) + pd.to_numeric(df.get("feridos_graves", 0), errors="coerce").fillna(0)
        out["tipo_acidente"] = df.get("tipo_acidente", "Não informado")
        out["fonte"] = "PRF Dados Abertos"
        out["url_fonte"] = url
        out["status_fonte"] = "real_prf_capitais"
        # valida geofence capital a capital
        validados = []
        for _, cap in pd.DataFrame(CAPITAIS_BRASIL).iterrows():
            sub = out[(out["uf"] == cap["uf"]) & (out["municipio"].map(normalize_text) == normalize_text(cap["municipio"]))].copy()
            if not sub.empty:
                validados.append(validate_geo(sub, geo_from_capital(dict(cap)), filter_out=True))
        out = pd.concat(validados, ignore_index=True) if validados else empty_prf_df()
        return out, f"PRF capitais coletada: {len(out)} registros reais dentro dos geofences. Fonte complementar, não inventário urbano municipal."
    except Exception as e:
        log_event("etl", "prf_capitais_error", str(e))
        return empty_prf_df(), f"PRF capitais falhou sem fallback: {e}"

def execute_active_apis(params: Dict[str, Any]) -> None:
    apis = read_table("api_sources")
    if apis.empty:
        ensure_default_api_sources()
        apis = read_table("api_sources")
    active = apis[apis["ativa"].fillna(0).astype(int) == 1]
    total = 0
    scope_all = params.get("scope_mode") == "Todas as capitais brasileiras"
    for _, api in active.iterrows():
        tipo = api["tipo"]
        try:
            if tipo == "ibge_municipios":
                if scope_all:
                    df, msg = capital_rows_df(), "Tabela de capitais brasileiras parametrizada para análise comparativa"
                else:
                    df, msg = collect_ibge_municipios(params["uf"])
                table = "stg_ibge_municipios"
            elif tipo == "osm_ativos":
                if scope_all:
                    df, msg = collect_osm_capitais(params)
                else:
                    df, msg = collect_osm_ativos(params["uf"], params["municipio"], params["geo"], allow_demo=params.get("allow_demo_fallback", False))
                table = "stg_osm_ativos"
            elif tipo == "prf_acidentes":
                if scope_all:
                    df, msg = collect_prf_capitais(params["ano"])
                else:
                    df, msg = collect_prf_acidentes(params["uf"], params["municipio"], params["ano"], params["geo"], allow_demo=params.get("allow_demo_fallback", False))
                table = "stg_prf_acidentes"
            elif tipo == "aneel_tarifas":
                df, msg = collect_aneel_tarifas(params["uf"], params["municipio"], params["tarifa_r_kwh"])
                table = "stg_aneel_tarifas"
            elif tipo == "dados_gov":
                df, msg = collect_dados_gov()
                table = "stg_dados_gov_catalogo"
            else:
                df = pd.DataFrame()
                msg = f"Tipo não implementado: {tipo}"
                table = f"stg_{safe_slug(tipo)}"
            write_table(table, df)
            append_api_run(api["nome"], "OK", len(df), table, msg)
            total += len(df)
        except Exception as e:
            append_api_run(api["nome"], "ERRO", 0, "", str(e))
            log_event("etl", "api_error", f"{api['nome']}: {e}")
    st.session_state["last_api_run"] = f"{now_iso()} — {len(active)} fontes executadas, {total} linhas geradas"
    log_event("etl", "execute_active_apis", st.session_state["last_api_run"])

# --------------------------------------------------------------------------------------
# Modelo analítico
# --------------------------------------------------------------------------------------

def classify_priority(score: float) -> str:
    if score >= 0.75:
        return "ALTA"
    if score >= 0.45:
        return "MÉDIA"
    return "BAIXA"


def asset_criticality(tipo: Any) -> float:
    """Peso estrutural do ativo urbano no diagnóstico, sem depender de acidentes.

    A criticidade não é decisão operacional; é um fator de triagem para que o
    dashboard continue gerando valor quando a base real de sinistros não estiver
    disponível. Usa apenas dados reais do ativo e parâmetros declarados.
    """
    t = str(tipo).lower()
    if "semaforo" in t:
        return 1.00
    if "iluminacao" in t or "street_lamp" in t:
        return 0.75
    if "ponto_onibus" in t or "bus" in t:
        return 0.45
    if "mobiliario" in t:
        return 0.35
    return 0.25


def classify_by_distribution(scores: pd.Series, has_real_accidents: bool) -> pd.Series:
    """Classificação dinâmica e transparente.

    Com acidentes reais, preserva limiares absolutos. Sem acidentes reais, evita
    que tudo fique BAIXA e passa a classificar uma triagem energética/cadastral
    por distribuição, sempre sinalizada como prova analítica, não decisão final.
    """
    scores = pd.to_numeric(scores, errors="coerce").fillna(0)
    if scores.empty:
        return pd.Series(dtype=str)
    if has_real_accidents:
        return scores.apply(classify_priority)
    q90 = float(scores.quantile(0.90))
    q60 = float(scores.quantile(0.60))
    def _cls(v: float) -> str:
        if v >= max(q90, 0.55):
            return "ALTA"
        if v >= max(q60, 0.35):
            return "MÉDIA"
        return "BAIXA"
    return scores.apply(_cls)


def intervention_rule(row: pd.Series) -> Tuple[str, str, str]:
    tipo = str(row.get("tipo_ativo", "")).lower()
    acid = float(row.get("acidentes_300m", 0) or 0)
    fer = float(row.get("feridos_300m", 0) or 0)
    econ = float(row.get("economia_rs_ano", 0) or 0)
    geo_ok = str(row.get("validacao_geografica", "OK")) == "OK"
    quality = float(row.get("qualidade_dado", 1) or 1)
    nivel = str(row.get("nivel_prioridade", "BAIXA"))
    fonte_ac = str(row.get("fonte_acidentes", "sem_base_real"))
    has_real_acc = fonte_ac == "real"
    modo = str(row.get("modo_prioridade", ""))

    if not geo_ok:
        return (
            "Revisar georreferenciamento",
            "Coordenada fora do recorte de análise. Validar origem, município e posição antes de qualquer decisão.",
            "Revisão cadastral",
        )
    if quality < 0.6:
        return (
            "Completar cadastro técnico",
            "Registro com baixa qualidade de dados. Recomenda-se complementar fonte, coordenada, tipo de ativo e metadados.",
            "Governança de dados",
        )

    if has_real_acc and tipo == "semaforo" and (acid >= 5 or fer >= 3):
        return (
            "Priorizar vistoria técnica semafórica",
            "Há base real de sinistros associada ao raio de análise. Avaliar temporização, visibilidade, travessia, fluxo e geometria viária.",
            "Segurança viária",
        )

    if "semaforo" in tipo and econ > 0:
        if nivel == "ALTA":
            return (
                "Priorizar diagnóstico de modernização semafórica",
                "Ativo semafórico com alto potencial analítico por economia energética e contexto territorial. Validar potência instalada, controlador, regime de operação e base municipal de sinistros.",
                "Eficiência energética e triagem técnica",
            )
        if nivel in ["MÉDIA", "MEDIA"]:
            return (
                "Programar vistoria de eficiência energética semafórica",
                "Semáforo com potencial de economia ou relevância territorial intermediária. Recomenda-se confirmar cadastro, potência real e necessidade de modernização LED.",
                "Eficiência energética",
            )
        return (
            "Manter monitoramento energético semafórico",
            "Semáforo com menor prioridade relativa no recorte atual. Manter no inventário e reavaliar quando houver base real de acidentes ou inventário oficial.",
            "Monitoramento energético",
        )

    if tipo in ["iluminacao_publica", "street_lamp"]:
        return (
            "Avaliar modernização e cadastro de iluminação",
            "Ponto de iluminação pode compor análise de eficiência energética e segurança urbana. Validar inventário oficial, potência e circuito de alimentação.",
            "Iluminação pública",
        )

    if "ponto_onibus" in tipo or "bus" in tipo:
        if nivel in ["ALTA", "MÉDIA", "MEDIA"]:
            return (
                "Revisar infraestrutura de parada e acessibilidade",
                "Ponto de ônibus em área de maior concentração de ativos ou relevância territorial. Avaliar abrigo, iluminação, acessibilidade e integração com sinalização.",
                "Mobilidade urbana",
            )
        return (
            "Manter cadastro e monitoramento do ponto de ônibus",
            "Ativo de mobilidade sem premissa energética direta. Útil para integração futura com acessibilidade, demanda e segurança viária.",
            "Cadastro urbano",
        )

    if nivel == "BAIXA":
        return (
            "Manter monitoramento e qualificar cadastro",
            "Baixa prioridade relativa no modelo atual. Qualquer remoção, reclassificação ou alteração operacional exige estudo técnico e validação do órgão competente.",
            "Monitoramento",
        )
    return (
        "Revisar prioridade com equipe técnica",
        "Ativo apresenta relevância intermediária. Recomenda-se análise complementar com dados locais, inventário oficial e vistoria.",
        "Triagem técnica",
    )


def build_analytic_tables(params: Dict[str, Any]) -> None:
    ativos = read_table("stg_osm_ativos")
    if ativos.empty:
        if params.get("allow_demo_fallback", False):
            ativos = demo_ativos(params["uf"], params["municipio"], params["geo"])
        else:
            ativos = pd.DataFrame(columns=["id_ativo","municipio","uf","tipo_ativo","nome_ativo","latitude","longitude","fonte"])
            log_event("model", "sem_ativos_reais", "Nenhum ativo real disponível; modo publicação sem fallback demonstrativo")
    ativos = ativos.copy()
    if "id_ativo" not in ativos.columns:
        ativos["id_ativo"] = [f"ATV-{i+1:04d}" for i in range(len(ativos))]
    for col in ["municipio", "uf", "tipo_ativo", "nome_ativo", "fonte"]:
        if col not in ativos.columns:
            ativos[col] = None
    if params.get("scope_mode") == "Todas as capitais brasileiras":
        # Em modo capitais, cada registro já foi validado pelo geofence da própria capital durante a coleta.
        # Não aplicamos o geofence de uma única cidade para não eliminar dados das demais capitais.
        if "validacao_geografica" not in ativos.columns:
            ativos["validacao_geografica"] = "OK"
    else:
        ativos = validate_geo(ativos, params["geo"], filter_out=params.get("filter_geo", True))

    # Garantia de schema: quando não há ativos reais, ou quando alguma fonte vem
    # sem latitude/longitude, validate_geo pode retornar DataFrame vazio sem as
    # colunas de auditoria geográfica. Mantemos as colunas obrigatórias para que
    # a modelagem dimensional não quebre e para preservar rastreabilidade.
    geo_schema_defaults = {
        "distancia_centro_km": None,
        "dentro_bbox": False,
        "dentro_raio": False,
        "dentro_area_estudo": False,
        "validacao_geografica": "SEM_COORDENADA",
        "motivo_validacao_geografica": "Sem coordenadas ou sem ativos reais disponíveis no recorte",
    }
    for _col, _default in geo_schema_defaults.items():
        if _col not in ativos.columns:
            ativos[_col] = _default

    ativos["qualidade_dado"] = 1.0
    ativos.loc[ativos["latitude"].isna() | ativos["longitude"].isna(), "qualidade_dado"] -= 0.4
    ativos.loc[ativos["fonte"].fillna("").eq("Fallback demonstrativo"), "qualidade_dado"] -= 0.2
    ativos["qualidade_dado"] = ativos["qualidade_dado"].clip(0, 1)

    municipios = read_table("stg_ibge_municipios")
    if municipios.empty:
        municipios = pd.DataFrame([{"cod_municipio_ibge": None, "municipio": params["municipio"], "uf": params["uf"], "fonte": "Manual"}])

    acidentes = read_table("stg_prf_acidentes")
    acidentes_reais = (not acidentes.empty) and ("status_fonte" not in acidentes.columns or not acidentes.get("status_fonte", pd.Series(dtype=str)).astype(str).str.contains("fallback", case=False, na=False).any())
    if acidentes.empty and params.get("allow_demo_fallback", False):
        acidentes = demo_acidentes(params["uf"], params["municipio"], params["ano"], params["geo"])
        acidentes_reais = False
    elif acidentes.empty:
        # Em modo publicação, não criamos fallback demonstrativo. Ainda assim,
        # mantemos o schema da tabela fato para que o pipeline e exportações
        # continuem auditáveis, indicando ausência de base real de acidentes.
        acidentes = pd.DataFrame(columns=[
            "id_acidente", "municipio", "uf", "ano", "data", "tipo_acidente",
            "mortos", "feridos", "latitude", "longitude", "fonte", "status_fonte",
            "validacao_geografica", "motivo_validacao_geografica",
        ])
        acidentes_reais = False

    prox_rows = []
    for _, a in ativos.iterrows():
        subset_count = 0
        mortos = 0.0
        feridos = 0.0
        for _, ac in acidentes.iterrows():
            dist = haversine_km(a.get("latitude"), a.get("longitude"), ac.get("latitude"), ac.get("longitude"))
            if dist is not None and dist <= params["raio_analise_km"]:
                subset_count += 1
                mortos += float(ac.get("mortos", 0) or 0)
                feridos += float(ac.get("feridos", 0) or 0)
        prox_rows.append(
            {
                "id_ativo": a.get("id_ativo"),
                "acidentes_300m": subset_count,
                "mortos_300m": mortos,
                "feridos_300m": feridos,
                "raio_km": params["raio_analise_km"],
                "fonte_acidentes": "real" if acidentes_reais else ("fallback_demonstrativo" if not acidentes.empty else "sem_base_real"),
            }
        )
    prox = pd.DataFrame(prox_rows)
    if prox.empty:
        prox = pd.DataFrame(columns=["id_ativo", "acidentes_300m", "mortos_300m", "feridos_300m", "raio_km", "fonte_acidentes"])
    merged = ativos.merge(prox, on="id_ativo", how="left")
    merged[["acidentes_300m", "mortos_300m", "feridos_300m"]] = merged[["acidentes_300m", "mortos_300m", "feridos_300m"]].fillna(0)

    # Cenário energético: potência relevante para semáforo e iluminação; mobiliário recebe zero por padrão.
    def potencia_atual(tipo: str) -> float:
        t = str(tipo).lower()
        if "semaforo" in t:
            return params["potencia_semaforo_antiga_w"]
        if "iluminacao" in t or "street_lamp" in t:
            return params["potencia_luminaria_antiga_w"]
        return 0.0

    def potencia_led(tipo: str) -> float:
        t = str(tipo).lower()
        if "semaforo" in t:
            return params["potencia_semaforo_led_w"]
        if "iluminacao" in t or "street_lamp" in t:
            return params["potencia_luminaria_led_w"]
        return 0.0

    # Garante colunas essenciais antes de montar o cenário energético.
    # Isso evita KeyError quando o usuário está em modo publicação sem fallback
    # e alguma API real não retorna dados para o recorte selecionado.
    cenario_required_defaults = {
        "id_ativo": None,
        "municipio": params.get("municipio"),
        "uf": params.get("uf"),
        "tipo_ativo": "nao_classificado",
        "acidentes_300m": 0,
        "feridos_300m": 0,
        "qualidade_dado": 0.0,
        "validacao_geografica": "SEM_DADO_REAL",
        "fonte_acidentes": "sem_base_real",
        "distancia_centro_km": None,
    }
    for _col, _default in cenario_required_defaults.items():
        if _col not in merged.columns:
            merged[_col] = _default
    cenario = merged[list(cenario_required_defaults.keys())].copy()
    cenario["potencia_antes_w"] = cenario["tipo_ativo"].apply(potencia_atual)
    cenario["potencia_depois_w"] = cenario["tipo_ativo"].apply(potencia_led)
    cenario["horas_dia"] = params["horas_dia"]
    cenario["dias_ano"] = 365
    cenario["tarifa_r_kwh"] = params["tarifa_r_kwh"]
    cenario["kwh_antes_ano"] = (cenario["potencia_antes_w"] / 1000) * cenario["horas_dia"] * cenario["dias_ano"]
    cenario["kwh_depois_ano"] = (cenario["potencia_depois_w"] / 1000) * cenario["horas_dia"] * cenario["dias_ano"]
    cenario["economia_kwh_ano"] = (cenario["kwh_antes_ano"] - cenario["kwh_depois_ano"]).clip(lower=0)
    cenario["economia_rs_ano"] = cenario["economia_kwh_ano"] * cenario["tarifa_r_kwh"]
    cenario["custo_modernizacao"] = cenario["tipo_ativo"].astype(str).str.lower().apply(lambda t: params["custo_modernizacao_semaforo"] if "semaforo" in t else (params["custo_modernizacao_luminaria"] if "iluminacao" in t or "street_lamp" in t else 0))
    cenario["payback_anos"] = cenario.apply(lambda r: (r["custo_modernizacao"] / r["economia_rs_ano"]) if r["economia_rs_ano"] > 0 else None, axis=1)

    # Índice de prioridade orientado pela metodologia do artigo:
    # - Se há acidentes reais georreferenciados, segurança viária domina o score.
    # - Se não há base real de acidentes, o app NÃO inventa acidentes: usa
    #   energia, criticidade do ativo e contexto territorial para gerar valor
    #   como triagem energética/cadastral, sempre com aviso metodológico.
    max_ac = max(float(cenario["acidentes_300m"].max() or 1), 1)
    max_fer = max(float(cenario["feridos_300m"].max() or 1), 1)
    max_econ = max(float(cenario["economia_rs_ano"].max() or 1), 1)
    cenario["score_acidentes"] = (cenario["acidentes_300m"] / max_ac).clip(0, 1)
    cenario["score_feridos"] = (cenario["feridos_300m"] / max_fer).clip(0, 1)
    cenario["score_energia"] = (cenario["economia_rs_ano"] / max_econ).clip(0, 1)
    cenario["score_criticidade_ativo"] = cenario["tipo_ativo"].apply(asset_criticality)
    eixo = str(params.get("eixo_analise", "Integrado"))
    def aderencia_eixo(tipo: Any) -> float:
        t = str(tipo).lower()
        if eixo.startswith("Iluminação"):
            if "iluminacao" in t or "street_lamp" in t: return 1.0
            if "semaforo" in t: return 0.65
            if "ponto_onibus" in t or "bus" in t: return 0.25
            return 0.20
        if eixo.startswith("Sinalização"):
            if "semaforo" in t: return 1.0
            if "iluminacao" in t: return 0.45
            if "ponto_onibus" in t or "bus" in t: return 0.35
            return 0.20
        if eixo.startswith("Mobilidade"):
            if "ponto_onibus" in t or "bus" in t: return 1.0
            if "semaforo" in t: return 0.75
            if "iluminacao" in t: return 0.50
            return 0.35
        return asset_criticality(tipo)
    cenario["score_aderencia_eixo"] = cenario["tipo_ativo"].apply(aderencia_eixo)
    if "distancia_centro_km" in merged.columns:
        dist = pd.to_numeric(merged["distancia_centro_km"], errors="coerce").fillna(0)
        max_dist = max(float(dist.max() or 1), 1)
        cenario["score_contexto_territorial"] = (1 - (dist / max_dist)).clip(0, 1).values
    else:
        cenario["score_contexto_territorial"] = 0.5
    cenario["score_qualidade"] = pd.to_numeric(cenario["qualidade_dado"], errors="coerce").fillna(0).clip(0, 1)

    has_real_accidents = bool(acidentes_reais and not acidentes.empty)
    if has_real_accidents:
        cenario["indice_prioridade"] = (
            cenario["score_acidentes"] * 0.42
            + cenario["score_feridos"] * 0.23
            + cenario["score_energia"] * 0.18
            + cenario["score_criticidade_ativo"] * 0.10
            + (1 - cenario["score_qualidade"]) * 0.07
        ).round(4)
        cenario["modo_prioridade"] = "seguranca_viaria_com_acidentes_reais"
        cenario["motivo_prioridade"] = "Score ponderado por sinistros reais, feridos, economia, criticidade do ativo e qualidade dos dados."
    else:
        if str(params.get("eixo_analise", "Integrado")).startswith("Iluminação"):
            cenario["indice_prioridade"] = (
                cenario["score_energia"] * 0.50
                + cenario["score_aderencia_eixo"] * 0.25
                + cenario["score_contexto_territorial"] * 0.15
                + (1 - cenario["score_qualidade"]) * 0.10
            ).round(4)
        else:
            cenario["indice_prioridade"] = (
                cenario["score_energia"] * 0.40
                + cenario["score_aderencia_eixo"] * 0.30
                + cenario["score_contexto_territorial"] * 0.20
                + (1 - cenario["score_qualidade"]) * 0.10
            ).round(4)
        cenario["modo_prioridade"] = "triagem_energia_contexto_sem_acidentes_reais"
        cenario["motivo_prioridade"] = "Não há base real de acidentes georreferenciada no recorte; prioridade calculada por economia, criticidade do ativo, centralidade territorial e qualidade."
    cenario["base_acidentes_validada"] = bool(has_real_accidents)
    cenario["nivel_prioridade"] = classify_by_distribution(cenario["indice_prioridade"], has_real_accidents).values

    dim_ativo = merged.merge(cenario[["id_ativo", "economia_rs_ano", "payback_anos", "indice_prioridade", "nivel_prioridade", "modo_prioridade", "motivo_prioridade", "base_acidentes_validada"]], on="id_ativo", how="left")

    sugestoes_rows = []
    for _, r in dim_ativo.iterrows():
        interv, just, categoria = intervention_rule(r)
        sugestoes_rows.append(
            {
                "id_ativo": r.get("id_ativo"),
                "tipo_ativo": r.get("tipo_ativo"),
                "nivel_prioridade": r.get("nivel_prioridade"),
                "intervencao_sugerida": interv,
                "justificativa": just,
                "categoria_intervencao": categoria,
                "origem_sugestao": "Regras explicáveis",
                "validacao_humana": "Obrigatória",
                "ts": now_iso(),
            }
        )
    sugestoes_cols = [
        "id_ativo", "tipo_ativo", "nivel_prioridade", "intervencao_sugerida",
        "justificativa", "categoria_intervencao", "origem_sugestao",
        "validacao_humana", "ts",
    ]
    sugestoes = pd.DataFrame(sugestoes_rows, columns=sugestoes_cols)

    write_table("dim_municipio", municipios)
    write_table("dim_ativo", dim_ativo)
    write_table("fato_acidentes", acidentes)
    write_table("fato_acidente_proximidade", prox)
    write_table("fato_cenario_energia", cenario)
    write_table("fato_intervencoes_sugeridas", sugestoes)
    build_ip_and_capitals_metrics(dim_ativo, cenario, params)
    build_energy_sensitivity(cenario, params)
    build_validation_protocol_table()
    build_governance_tables()
    build_quality_metrics()
    build_dictionary()
    build_dax_table()
    st.session_state["last_analytic_build"] = f"{now_iso()} — {len(dim_ativo)} ativos e {len(sugestoes)} sugestões"
    log_event("model", "build_analytic_tables", st.session_state["last_analytic_build"])




def build_ip_and_capitals_metrics(dim_ativo: pd.DataFrame, cenario: pd.DataFrame, params: Dict[str, Any]) -> None:
    """Gera métricas de IP (Iluminação Pública) e ranking comparativo de capitais.
    Usa apenas ativos reais disponíveis no OSM/Overpass e premissas declaradas. Não substitui inventário oficial.
    """
    if dim_ativo.empty:
        empty_ip = pd.DataFrame(columns=["municipio","uf","ativos_total","pontos_ip_mapeados","semaforos_mapeados","pontos_onibus_mapeados","economia_ip_rs_ano","economia_semaforos_rs_ano","ip_por_1000_ativos","qualidade_media","observacao"])
        write_table("fato_metricas_ip", empty_ip)
        write_table("fato_ranking_capitais", empty_ip)
        return
    base = dim_ativo.copy()
    if not cenario.empty and "id_ativo" in base.columns:
        cols = [c for c in ["id_ativo","economia_rs_ano","kwh_antes_ano","kwh_depois_ano","indice_prioridade"] if c in cenario.columns]
        base = base.merge(cenario[cols], on="id_ativo", how="left", suffixes=("", "_cen"))
    for col in ["economia_rs_ano","kwh_antes_ano","kwh_depois_ano","indice_prioridade"]:
        if col not in base.columns:
            base[col] = 0
    base["is_ip"] = base["tipo_ativo"].astype(str).str.contains("iluminacao|street_lamp", case=False, na=False)
    base["is_semaforo"] = base["tipo_ativo"].astype(str).str.contains("semaforo", case=False, na=False)
    base["is_bus"] = base["tipo_ativo"].astype(str).str.contains("ponto_onibus|bus", case=False, na=False)
    rows = []
    for (mun, uf), g in base.groupby(["municipio","uf"], dropna=False):
        total = len(g)
        ip = int(g["is_ip"].sum())
        sem = int(g["is_semaforo"].sum())
        bus = int(g["is_bus"].sum())
        econ_ip = float(g.loc[g["is_ip"], "economia_rs_ano"].sum() or 0)
        econ_sem = float(g.loc[g["is_semaforo"], "economia_rs_ano"].sum() or 0)
        rows.append({
            "municipio": mun,
            "uf": uf,
            "ativos_total": total,
            "pontos_ip_mapeados": ip,
            "semaforos_mapeados": sem,
            "pontos_onibus_mapeados": bus,
            "mobiliario_mapeado": int(total - ip - sem - bus),
            "potencia_ip_antes_kw": round((ip * float(params.get("potencia_luminaria_antiga_w", 150))) / 1000, 3),
            "potencia_ip_led_kw": round((ip * float(params.get("potencia_luminaria_led_w", 60))) / 1000, 3),
            "economia_ip_rs_ano": econ_ip,
            "economia_semaforos_rs_ano": econ_sem,
            "economia_total_rs_ano": float(g["economia_rs_ano"].sum() or 0),
            "ip_por_1000_ativos": round((ip / total * 1000), 2) if total else 0,
            "qualidade_media": round(float(pd.to_numeric(g.get("qualidade_dado", pd.Series([1]*len(g))), errors="coerce").fillna(0).mean() or 0), 4),
            "score_prioridade_medio": round(float(pd.to_numeric(g["indice_prioridade"], errors="coerce").fillna(0).mean() or 0), 4),
            "observacao": "Métrica baseada em OSM/Overpass; não substitui inventário oficial de iluminação pública."
        })
    ip_df = pd.DataFrame(rows)
    if not ip_df.empty:
        max_econ = max(float(ip_df["economia_total_rs_ano"].max() or 1), 1)
        max_assets = max(float(ip_df["ativos_total"].max() or 1), 1)
        max_ip = max(float(ip_df["pontos_ip_mapeados"].max() or 1), 1)
        ip_df["score_comparativo"] = (
            (ip_df["economia_total_rs_ano"] / max_econ) * 0.45 +
            (ip_df["ativos_total"] / max_assets) * 0.25 +
            (ip_df["pontos_ip_mapeados"] / max_ip) * 0.20 +
            ip_df["qualidade_media"] * 0.10
        ).round(4)
        ip_df["ranking_geral"] = ip_df["score_comparativo"].rank(ascending=False, method="dense").astype(int)
        ranking = ip_df.sort_values(["ranking_geral","economia_total_rs_ano"], ascending=[True, False]).copy()
    else:
        ranking = ip_df.copy()
    write_table("fato_metricas_ip", ip_df)
    write_table("fato_ranking_capitais", ranking)

def build_energy_sensitivity(cenario: pd.DataFrame, params: Dict[str, Any]) -> None:
    """Gera análise de sensibilidade para evitar apresentar economia como valor único absoluto."""
    if cenario.empty:
        write_table("fato_sensibilidade_energia", pd.DataFrame(columns=["cenario","fator_potencia","fator_tarifa","economia_rs_ano","observacao"]))
        return
    base = float(cenario.get("economia_rs_ano", pd.Series(dtype=float)).sum() or 0)
    scenarios = [
        ("Conservador", 0.70, 0.85, "Premissas reduzidas para evitar superestimação inicial."),
        ("Base", 1.00, 1.00, "Premissas atualmente configuradas no app."),
        ("Otimista", 1.20, 1.15, "Premissas superiores; usar apenas como teto exploratório."),
    ]
    rows = []
    for nome, fpot, ftarifa, obs in scenarios:
        rows.append({
            "cenario": nome,
            "fator_potencia": fpot,
            "fator_tarifa": ftarifa,
            "economia_rs_ano": round(base * fpot * ftarifa, 2),
            "observacao": obs,
            "validacao_tecnica": "Obrigatória antes de uso decisório",
        })
    write_table("fato_sensibilidade_energia", pd.DataFrame(rows))


def build_validation_protocol_table() -> None:
    rows = [
        ["Utilidade", "Especialista avalia se o dashboard ajuda a priorizar diagnóstico", "Formulário de validação externa", "Pendente/Coletável"],
        ["Clareza", "Especialista avalia compreensão de KPIs, mapa e sugestões", "Nota 1-5 e observações", "Pendente/Coletável"],
        ["Rastreabilidade", "Verificar se fonte, timestamp, geofence e dicionário são suficientes", "Tabelas events, api_runs, dicionario_dados", "Implementado"],
        ["Aplicabilidade", "Avaliar se município poderia executar com infraestrutura comum", "Teste local e opinião de usuário", "Parcial"],
        ["Confiabilidade", "Avaliar limitações de OSM, PRF e premissas energéticas", "Notas de fonte e validação humana", "Parcial"],
    ]
    write_table("validation_protocol", pd.DataFrame(rows, columns=["criterio","como_avaliar","evidencia_gerada","status"]))

def build_governance_tables() -> None:
    df = pd.DataFrame(
        [
            ["Minimização", "Coletar somente campos necessários ao diagnóstico territorial", "LGPD", "Ativa"],
            ["Anonimização", "Remover dados pessoais se aparecerem em bases importadas", "LGPD", "Ativa"],
            ["Finalidade", "Apoiar diagnóstico preliminar de ativos urbanos", "LGPD/LAI", "Ativa"],
            ["Rastreabilidade", "Registrar fonte, URL, data de coleta e transformação", "Governança", "Ativa"],
            ["Validação geográfica", "Eliminar ou sinalizar coordenadas fora do recorte", "Qualidade", "Ativa"],
            ["Validação humana", "Sugestões não substituem estudo técnico ou órgão competente", "Responsabilidade", "Ativa"],
        ],
        columns=["principio", "aplicacao", "base", "status"],
    )
    write_table("governanca_lgpd", df)


def build_quality_metrics() -> None:
    rows = []
    for t in list_tables()["tabela"].tolist():
        if t.startswith("sqlite_"):
            continue
        df = read_table(t)
        if df.empty:
            rows.append({"tabela": t, "linhas": 0, "colunas": 0, "completude_media": 0, "duplicadas": 0})
        else:
            comp = 1 - df.isna().mean().mean()
            rows.append({"tabela": t, "linhas": len(df), "colunas": len(df.columns), "completude_media": round(float(comp), 4), "duplicadas": int(df.duplicated().sum())})
    write_table("metricas_qualidade", pd.DataFrame(rows))


def build_dictionary() -> None:
    rows = []
    for t in list_tables()["tabela"].tolist():
        if t in ["dicionario_dados"]:
            continue
        df = read_table(t, limit=50)
        for col in df.columns:
            rows.append(
                {
                    "tabela": t,
                    "campo": col,
                    "tipo_inferido": str(df[col].dtype),
                    "nulos_amostra": int(df[col].isna().sum()),
                    "descricao": infer_column_description(t, col),
                }
            )
    write_table("dicionario_dados", pd.DataFrame(rows))


def infer_column_description(t: str, col: str) -> str:
    mapping = {
        "id_ativo": "Identificador único do ativo urbano.",
        "tipo_ativo": "Classificação do ativo urbano.",
        "latitude": "Coordenada geográfica em graus decimais.",
        "longitude": "Coordenada geográfica em graus decimais.",
        "nivel_prioridade": "Classificação preliminar de prioridade.",
        "intervencao_sugerida": "Sugestão técnica preliminar, pendente de validação humana.",
        "economia_rs_ano": "Economia financeira anual estimada.",
        "payback_anos": "Tempo de retorno simples do investimento.",
    }
    return mapping.get(col, f"Campo {col} da tabela {t}.")


def build_dax_table() -> None:
    df = pd.DataFrame(
        [
            ["Qtd Ativos", "Qtd Ativos = DISTINCTCOUNT(dim_ativo[id_ativo])"],
            ["Qtd Acidentes", "Qtd Acidentes = SUM(fato_acidente_proximidade[acidentes_300m])"],
            ["Feridos", "Feridos = SUM(fato_acidente_proximidade[feridos_300m])"],
            ["Economia R$ Ano", "Economia R$ Ano = SUM(fato_cenario_energia[economia_rs_ano])"],
            ["Payback Médio", "Payback Médio = AVERAGE(fato_cenario_energia[payback_anos])"],
            ["Índice Prioridade", "Índice Prioridade = AVERAGE(fato_cenario_energia[indice_prioridade])"],
        ],
        columns=["nome_medida", "formula_dax"],
    )
    write_table("dax_sugerido", df)

# --------------------------------------------------------------------------------------
# IA
# --------------------------------------------------------------------------------------

def read_ai_settings() -> Dict[str, Any]:
    df = read_table("ai_settings")
    if df.empty:
        init_db()
        df = read_table("ai_settings")
    row = df.iloc[0].to_dict()
    row["enabled"] = bool(int(row.get("enabled", 0)))
    row["autostart_ollama"] = bool(int(row.get("autostart_ollama", 0)))
    return row


def save_ai_settings(values: Dict[str, Any]) -> None:
    with conn() as c:
        c.execute(
            """
            UPDATE ai_settings SET provider=?, enabled=?, autostart_ollama=?, endpoint=?, model=?, temperature=?, system_prompt=?, updated_at=? WHERE id=1
            """,
            (
                values.get("provider", "rules"),
                int(values.get("enabled", False)),
                int(values.get("autostart_ollama", False)),
                values.get("endpoint", "http://localhost:11434/api/generate"),
                values.get("model", "llama3.2:1b"),
                float(values.get("temperature", 0.1)),
                values.get("system_prompt", ""),
                now_iso(),
            ),
        )
    log_event("ai", "settings_update", f"provider={values.get('provider')} model={values.get('model')}")


def detect_hardware_profile() -> Dict[str, Any]:
    ram_gb = None
    try:
        if platform.system().lower() == "windows":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            ram_gb = round(stat.ullTotalPhys / (1024**3), 1)
        else:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                mem = f.read()
            m = re.search(r"MemTotal:\s+(\d+)", mem)
            if m:
                ram_gb = round(int(m.group(1)) / 1024 / 1024, 1)
    except Exception:
        ram_gb = None
    gpu_name = "Não detectada"
    vram_gb = 0.0
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
        if p.returncode == 0 and p.stdout.strip():
            line = p.stdout.strip().splitlines()[0]
            parts = [x.strip() for x in line.split(",")]
            gpu_name = parts[0]
            vram_gb = round(float(parts[1]) / 1024, 1)
    except Exception:
        pass
    if vram_gb >= 8 or (ram_gb and ram_gb >= 24):
        model = "llama3.1:8b"
    elif (ram_gb and ram_gb >= 8) or vram_gb >= 4:
        model = "llama3.2:3b"
    else:
        model = "llama3.2:1b"
    return {"ram_gb": ram_gb, "gpu": gpu_name, "vram_gb": vram_gb, "modelo_sugerido": model, "so": platform.platform()}


def start_ollama() -> Tuple[bool, str]:
    try:
        # Testa antes
        ok, _, _ = request_json("http://localhost:11434/api/tags", timeout=2)
        if ok:
            return True, "Ollama já está ativo."
        subprocess.Popen(
            ["ollama", "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        time.sleep(2)
        return True, "Ollama iniciado em segundo plano."
    except FileNotFoundError:
        return False, "Ollama não encontrado. Instale o Ollama ou use regras locais."
    except Exception as e:
        return False, friendly_ai_error(str(e))


def ollama_generate(prompt: str, settings: Optional[Dict[str, Any]] = None, timeout: int = 120) -> Tuple[bool, str]:
    settings = settings or read_ai_settings()
    payload = {
        "model": settings.get("model", "llama3.2:1b"),
        "prompt": f"{settings.get('system_prompt','')}\n\n{prompt}",
        "stream": False,
        "options": {"temperature": float(settings.get("temperature", 0.1))},
    }
    try:
        r = requests.post(settings.get("endpoint", "http://localhost:11434/api/generate"), json=payload, timeout=timeout)
        if r.status_code >= 400:
            return False, friendly_ai_error(r.text)
        return True, r.json().get("response", "")
    except Exception as e:
        return False, friendly_ai_error(str(e))


def suggest_column_from_text(texto: str, use_ai: bool = False) -> Dict[str, Any]:
    base_name = safe_slug(texto, 42)
    low = normalize_text(texto)
    tipo = "texto"
    tabela = "dim_ativo"
    fonte = "Base analítica local"
    regra = "Preencher por regras locais explicáveis."
    descricao = f"Campo sugerido a partir da solicitação do usuário: {texto}"
    if "COORD" in low or "LAT" in low or "LONG" in low or "MAP" in low:
        base_name = "coordenada_ponto"
        tipo = "coordenada"
        regra = "Concatenar latitude e longitude do ativo em formato lat,lon."
        descricao = "Coordenada consolidada do ponto para uso em mapa e auditoria geográfica."
    elif "ACIDENT" in low:
        base_name = "acidentes_proximos"
        tipo = "numero"
        regra = "Usar fato_acidente_proximidade.acidentes_300m por id_ativo."
        descricao = "Quantidade de acidentes próximos ao ativo dentro do raio de análise."
        fonte = "PRF/municipal + regra de proximidade"
    elif "FERID" in low or "VITIM" in low:
        base_name = "feridos_proximos"
        tipo = "numero"
        regra = "Usar fato_acidente_proximidade.feridos_300m por id_ativo."
        descricao = "Quantidade de feridos próximos ao ativo dentro do raio de análise."
    elif "POT" in low or "ENERG" in low or "ECONOM" in low or "PAYBACK" in low:
        base_name = "economia_energia_estimativa"
        tipo = "formula"
        tabela = "fato_cenario_energia"
        regra = "Calcular economia_kwh_ano e economia_rs_ano com base em potência antes/depois, horas e tarifa."
        descricao = "Estimativa de economia energética e financeira anual do ativo."
        fonte = "ANEEL/premissas energéticas"
    elif "SUGEST" in low or "INTERVEN" in low or "TECNIC" in low or "REMO" in low or "ALTER" in low:
        base_name = "resumo_sugestao_tecnica"
        tipo = "texto"
        tabela = "dim_ativo"
        regra = "Vincular intervenção_sugerida e justificativa a partir de fato_intervencoes_sugeridas."
        descricao = "Resumo da sugestão técnica preliminar para exibição no dashboard e tooltip do mapa."
        fonte = "Regras explicáveis/IA de apoio"
    elif "QUALID" in low or "LGPD" in low:
        base_name = "avaliacao_governanca_dado"
        tipo = "texto"
        regra = "Avaliar completude, coordenada, fonte e presença de risco de dado pessoal."
        descricao = "Avaliação resumida da qualidade e governança do registro."

    if use_ai:
        ok, resp = ollama_generate(
            "Responda em JSON com chaves nome_coluna, descricao, tipo_dado, tabela_alvo, regra_formula, fonte_sugerida. Solicitação: " + texto
        )
        if ok:
            try:
                m = re.search(r"\{.*\}", resp, re.S)
                parsed = json.loads(m.group(0) if m else resp)
                return {
                    "texto_usuario": texto,
                    "nome_coluna": safe_slug(parsed.get("nome_coluna", base_name), 48),
                    "tabela_alvo": parsed.get("tabela_alvo", tabela),
                    "descricao": parsed.get("descricao", descricao),
                    "tipo_dado": parsed.get("tipo_dado", tipo),
                    "regra_formula": parsed.get("regra_formula", regra),
                    "fonte_sugerida": parsed.get("fonte_sugerida", fonte),
                    "origem": "ollama",
                }
            except Exception:
                pass
    return {"texto_usuario": texto, "nome_coluna": base_name, "tabela_alvo": tabela, "descricao": descricao, "tipo_dado": tipo, "regra_formula": regra, "fonte_sugerida": fonte, "origem": "regras"}


def insert_ai_suggestion(s: Dict[str, Any]) -> None:
    with conn() as c:
        c.execute(
            """
            INSERT INTO ai_suggested_columns
            (ts, texto_usuario, nome_coluna, tabela_alvo, descricao, tipo_dado, regra_formula, fonte_sugerida, status, origem)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'sugerida', ?)
            """,
            (now_iso(), s["texto_usuario"], s["nome_coluna"], s["tabela_alvo"], s["descricao"], s["tipo_dado"], s["regra_formula"], s["fonte_sugerida"], s.get("origem", "regras")),
        )
    log_event("ai", "suggest_column", s["nome_coluna"])


def materialize_suggested_column(row: Dict[str, Any]) -> Tuple[bool, str]:
    target = row.get("tabela_alvo") or "dim_ativo"
    col = safe_slug(row.get("nome_coluna"), 48)
    if not table_exists(target):
        return False, f"Tabela alvo '{target}' não existe. Gere as tabelas analíticas primeiro."
    df = read_table(target)
    if col in df.columns:
        return False, f"Coluna '{col}' já existe em '{target}'. Pulada."
    regra = normalize_text(row.get("regra_formula", "") + " " + row.get("descricao", "") + " " + col)
    if "COORD" in regra:
        if {"latitude", "longitude"}.issubset(df.columns):
            df[col] = df["latitude"].astype(str) + ", " + df["longitude"].astype(str)
        else:
            df[col] = None
    elif "ACIDENT" in regra and table_exists("fato_acidente_proximidade") and "id_ativo" in df.columns:
        prox = read_table("fato_acidente_proximidade")[["id_ativo", "acidentes_300m"]]
        df = df.merge(prox, on="id_ativo", how="left", suffixes=("", "_novo"))
        df[col] = df["acidentes_300m_novo"].fillna(df.get("acidentes_300m", 0)).fillna(0)
        df = df.drop(columns=[c for c in ["acidentes_300m_novo"] if c in df.columns])
    elif "FERID" in regra and table_exists("fato_acidente_proximidade") and "id_ativo" in df.columns:
        prox = read_table("fato_acidente_proximidade")[["id_ativo", "feridos_300m"]]
        df = df.merge(prox, on="id_ativo", how="left", suffixes=("", "_novo"))
        df[col] = df["feridos_300m_novo"].fillna(df.get("feridos_300m", 0)).fillna(0)
        df = df.drop(columns=[c for c in ["feridos_300m_novo"] if c in df.columns])
    elif "SUGEST" in regra or "INTERVEN" in regra or "TECNIC" in regra:
        if table_exists("fato_intervencoes_sugeridas") and "id_ativo" in df.columns:
            sug = read_table("fato_intervencoes_sugeridas")[["id_ativo", "intervencao_sugerida", "justificativa"]]
            sug[col] = sug["intervencao_sugerida"].fillna("") + " — " + sug["justificativa"].fillna("")
            df = df.merge(sug[["id_ativo", col]], on="id_ativo", how="left")
        else:
            df[col] = "Sem sugestão disponível"
    elif "ECONOM" in regra and table_exists("fato_cenario_energia") and "id_ativo" in df.columns:
        ce = read_table("fato_cenario_energia")[["id_ativo", "economia_rs_ano"]]
        df = df.merge(ce, on="id_ativo", how="left", suffixes=("", "_novo"))
        df[col] = df["economia_rs_ano_novo"].fillna(df.get("economia_rs_ano", 0)).fillna(0)
        df = df.drop(columns=[c for c in ["economia_rs_ano_novo"] if c in df.columns])
    else:
        df[col] = "Pendente de regra específica / validação humana"
    write_table(target, df)
    with conn() as c:
        c.execute(
            "INSERT INTO ai_materialized_columns (ts, nome_coluna, tabela_alvo, descricao, tipo_dado, origem, linhas_afetadas) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (now_iso(), col, target, row.get("descricao", ""), row.get("tipo_dado", "texto"), row.get("origem", "regras"), len(df)),
        )
        if row.get("id"):
            c.execute("UPDATE ai_suggested_columns SET status='aplicada' WHERE id=?", (int(row["id"]),))
    build_dictionary()
    log_event("ai", "materialize_column", f"{target}.{col}")
    return True, f"Coluna '{col}' criada em '{target}' com {len(df)} linhas."


def process_all_suggested_columns() -> Tuple[int, List[str]]:
    suggestions = read_table("ai_suggested_columns")
    if suggestions.empty:
        return 0, ["Nenhuma sugestão cadastrada."]
    msgs = []
    count = 0
    for _, r in suggestions.iterrows():
        if str(r.get("status", "")).lower() in ["aplicada", "descartada"]:
            continue
        target = r.get("tabela_alvo") or "dim_ativo"
        col = safe_slug(r.get("nome_coluna"), 48)
        if table_exists(target):
            df_check = read_table(target, limit=1)
            if col in df_check.columns:
                msgs.append(f"⏭️ Coluna '{col}' já existe em '{target}'. Pulada.")
                continue
        ok, msg = materialize_suggested_column(r.to_dict())
        msgs.append(("✅ " if ok else "⚠️ ") + msg)
        if ok:
            count += 1
    return count, msgs


def analyze_bases_and_suggest(params: Dict[str, Any]) -> Tuple[int, List[str]]:
    prompts = [
        "Criar coluna com resumo da sugestão técnica por ativo no mapa",
        "Criar coluna com acidentes próximos ao ativo no raio de análise",
        "Criar coluna com feridos próximos ao ativo",
        "Criar coluna de coordenada do ponto para auditoria geográfica",
        "Criar coluna com avaliação de governança e qualidade do dado",
        "Criar coluna de economia energética estimada e payback",
    ]
    settings = read_ai_settings()
    use_ai = settings.get("enabled") and settings.get("provider") == "ollama"
    for p in prompts:
        s = suggest_column_from_text(p, use_ai=bool(use_ai))
        insert_ai_suggestion(s)
    count, msgs = process_all_suggested_columns()
    log_event("ai", "analyze_bases", f"{len(prompts)} sugestões criadas; {count} colunas processadas")
    return count, msgs

# --------------------------------------------------------------------------------------
# Exportação
# --------------------------------------------------------------------------------------

def export_all_tables() -> Tuple[Path, List[str]]:
    EXPORT_DIR.mkdir(exist_ok=True)
    erros = []
    tabs = list_tables()
    for t in tabs["tabela"].tolist():
        try:
            df = read_table(t)
            df.to_csv(EXPORT_DIR / f"{t}.csv", index=False, encoding="utf-8-sig")
            try:
                df.to_parquet(EXPORT_DIR / f"{t}.parquet", index=False)
            except Exception:
                pass
        except Exception as e:
            erros.append(f"{t}: {e}")
    try:
        with pd.ExcelWriter(EXPORT_DIR / "geo_analytics_powerbi.xlsx", engine="openpyxl") as writer:
            for t in tabs["tabela"].tolist():
                try:
                    read_table(t).to_excel(writer, sheet_name=t[:31], index=False)
                except Exception as e:
                    erros.append(f"xlsx/{t}: {e}")
    except Exception as e:
        erros.append(f"xlsx geral: {e}")
    if erros:
        log_event("export", "export_partial_error", "; ".join(erros))
    else:
        log_event("export", "export_all_tables", "Exportação concluída")
    return EXPORT_DIR, erros

# --------------------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------------------

st.set_page_config(page_title=APP_NAME, page_icon="🛰️", layout="wide")
init_db()

STYLE = """
<style>
.block-container {padding-top: 1rem; padding-bottom: 2rem;}
.metric-card {background:#ffffff;border:1px solid #E5E7EB;border-radius:12px;padding:16px;box-shadow:0 1px 2px rgba(0,0,0,.04)}
.small-muted {color:#6B7280;font-size:0.85rem}
.good {color:#15803d;font-weight:700}
.warn {color:#b45309;font-weight:700}
.bad {color:#b91c1c;font-weight:700}
</style>
"""
st.markdown(STYLE, unsafe_allow_html=True)


def sidebar_params() -> Dict[str, Any]:
    st.sidebar.title("🛰️ Geo Analytics")
    st.sidebar.caption("Arquitetura local para ativos urbanos com dados públicos")
    st.sidebar.info("⬆️ Configure o recorte antes de executar APIs ou gerar tabelas.")

    st.sidebar.subheader("🗺️ Recorte de análise")
    scope_mode = st.sidebar.selectbox("Escopo", ["Município selecionado", "Todas as capitais brasileiras"], index=0, help="Use todas as capitais para análise comparativa nacional; pode demorar por usar Overpass em lote.")
    eixo_analise = st.sidebar.selectbox("Eixo analítico", ["Integrado", "Iluminação pública (IP)", "Sinalização semafórica", "Mobilidade/ônibus"], index=0)
    capital_label = st.sidebar.selectbox("Capital pré-configurada", CAPITAIS_LABELS, index=CAPITAIS_LABELS.index("São Luís - MA") if "São Luís - MA" in CAPITAIS_LABELS else 0)
    cap = capital_by_label(capital_label)
    uf = st.sidebar.text_input("UF", value=cap["uf"], max_chars=2, key="uf_input").upper()
    municipio = st.sidebar.text_input("Município", value=cap["municipio"], key="municipio_input")
    ano = int(st.sidebar.number_input("Ano-base", min_value=2015, max_value=2030, value=int(st.session_state.get("ano", 2024)), step=1))
    if scope_mode == "Todas as capitais brasileiras":
        limite_capitais = int(st.sidebar.number_input("Limite de capitais por execução", min_value=1, max_value=len(CAPITAIS_BRASIL), value=int(st.session_state.get("limite_capitais", len(CAPITAIS_BRASIL))), step=1, help="Para teste, use 3 a 5; para o artigo, use 27."))
    else:
        limite_capitais = 1
    st.session_state["uf"] = uf
    st.session_state["municipio"] = municipio
    st.session_state["ano"] = ano
    st.session_state["scope_mode"] = scope_mode
    st.session_state["eixo_analise"] = eixo_analise
    st.session_state["limite_capitais"] = limite_capitais

    geo = get_geo_state(uf, municipio)
    with st.sidebar.expander("⚙️ Configurações avançadas", expanded=False):
        st.markdown("**Validação geográfica**")
        filter_geo = st.checkbox("Filtrar pontos fora da área", value=st.session_state.get("filter_geo", True))
        c1, c2 = st.columns(2)
        with c1:
            centro_lat = st.number_input("Centro lat", value=float(geo["centro_lat"]), format="%.6f", key=f"centro_lat_{uf}_{safe_slug(municipio)}")
            bbox_s = st.number_input("BBOX sul", value=float(geo["bbox_s"]), format="%.6f", key=f"bbox_s_{uf}_{safe_slug(municipio)}")
            bbox_n = st.number_input("BBOX norte", value=float(geo["bbox_n"]), format="%.6f", key=f"bbox_n_{uf}_{safe_slug(municipio)}")
        with c2:
            centro_lon = st.number_input("Centro lon", value=float(geo["centro_lon"]), format="%.6f", key=f"centro_lon_{uf}_{safe_slug(municipio)}")
            bbox_w = st.number_input("BBOX oeste", value=float(geo["bbox_w"]), format="%.6f", key=f"bbox_w_{uf}_{safe_slug(municipio)}")
            bbox_e = st.number_input("BBOX leste", value=float(geo["bbox_e"]), format="%.6f", key=f"bbox_e_{uf}_{safe_slug(municipio)}")
        raio_km = st.number_input("Raio máximo do recorte (km)", min_value=1.0, max_value=300.0, value=float(geo["raio_km"]), step=1.0)
        if st.button("Aplicar geo"):
            key = f"geo_{uf}_{safe_slug(municipio)}"
            st.session_state[key] = {
                "centro_lat": centro_lat,
                "centro_lon": centro_lon,
                "bbox_s": bbox_s,
                "bbox_w": bbox_w,
                "bbox_n": bbox_n,
                "bbox_e": bbox_e,
                "raio_km": raio_km,
            }
            st.success("Recorte geográfico aplicado.")
            st.rerun()
        st.markdown("**Premissas energéticas**")
        tarifa_r_kwh = st.number_input("Tarifa R$/kWh", min_value=0.01, max_value=5.0, value=float(st.session_state.get("tarifa_r_kwh", 0.85)), step=0.01)
        horas_dia = st.number_input("Horas/dia", min_value=1, max_value=24, value=int(st.session_state.get("horas_dia", 24)))
        pot_sem_ant = st.number_input("Semáforo antigo (W)", min_value=0, max_value=5000, value=int(st.session_state.get("pot_sem_ant", 900)), step=10)
        pot_sem_led = st.number_input("Semáforo LED (W)", min_value=0, max_value=5000, value=int(st.session_state.get("pot_sem_led", 240)), step=10)
        pot_lum_ant = st.number_input("Luminária antiga (W)", min_value=0, max_value=2000, value=int(st.session_state.get("pot_lum_ant", 150)), step=5)
        pot_lum_led = st.number_input("Luminária LED (W)", min_value=0, max_value=2000, value=int(st.session_state.get("pot_lum_led", 60)), step=5)
        custo_sem = st.number_input("Custo semáforo R$", min_value=0, max_value=1000000, value=int(st.session_state.get("custo_sem", 8000)), step=500)
        custo_lum = st.number_input("Custo luminária R$", min_value=0, max_value=1000000, value=int(st.session_state.get("custo_lum", 1200)), step=100)
        raio_analise_km = st.number_input("Raio acidentes (km)", min_value=0.05, max_value=5.0, value=float(st.session_state.get("raio_analise_km", 0.3)), step=0.05)
        st.markdown("**Modo publicação e dados**")
        strict_publication = st.checkbox("Modo publicação: usar somente dados reais", value=st.session_state.get("strict_publication", True), help="Quando ativo, o app não usa fallback demonstrativo se uma fonte pública falhar.")
        allow_demo_fallback = not strict_publication
    # valores fora do expander devem manter session_state
    st.session_state["filter_geo"] = filter_geo
    st.session_state["tarifa_r_kwh"] = locals().get("tarifa_r_kwh", st.session_state.get("tarifa_r_kwh", 0.85))
    st.session_state["horas_dia"] = locals().get("horas_dia", st.session_state.get("horas_dia", 24))
    st.session_state["pot_sem_ant"] = locals().get("pot_sem_ant", st.session_state.get("pot_sem_ant", 900))
    st.session_state["pot_sem_led"] = locals().get("pot_sem_led", st.session_state.get("pot_sem_led", 240))
    st.session_state["pot_lum_ant"] = locals().get("pot_lum_ant", st.session_state.get("pot_lum_ant", 150))
    st.session_state["pot_lum_led"] = locals().get("pot_lum_led", st.session_state.get("pot_lum_led", 60))
    st.session_state["custo_sem"] = locals().get("custo_sem", st.session_state.get("custo_sem", 8000))
    st.session_state["custo_lum"] = locals().get("custo_lum", st.session_state.get("custo_lum", 1200))
    st.session_state["raio_analise_km"] = locals().get("raio_analise_km", st.session_state.get("raio_analise_km", 0.3))
    st.session_state["strict_publication"] = locals().get("strict_publication", st.session_state.get("strict_publication", True))
    st.session_state["allow_demo_fallback"] = locals().get("allow_demo_fallback", not st.session_state.get("strict_publication", True))
    return {
        "uf": uf,
        "municipio": municipio,
        "ano": ano,
        "geo": get_geo_state(uf, municipio),
        "filter_geo": st.session_state.get("filter_geo", True),
        "tarifa_r_kwh": float(st.session_state.get("tarifa_r_kwh", 0.85)),
        "horas_dia": int(st.session_state.get("horas_dia", 24)),
        "potencia_semaforo_antiga_w": int(st.session_state.get("pot_sem_ant", 900)),
        "potencia_semaforo_led_w": int(st.session_state.get("pot_sem_led", 240)),
        "potencia_luminaria_antiga_w": int(st.session_state.get("pot_lum_ant", 150)),
        "potencia_luminaria_led_w": int(st.session_state.get("pot_lum_led", 60)),
        "custo_modernizacao_semaforo": int(st.session_state.get("custo_sem", 8000)),
        "custo_modernizacao_luminaria": int(st.session_state.get("custo_lum", 1200)),
        "raio_analise_km": float(st.session_state.get("raio_analise_km", 0.3)),
        "strict_publication": bool(st.session_state.get("strict_publication", True)),
        "allow_demo_fallback": bool(st.session_state.get("allow_demo_fallback", False)),
        "scope_mode": st.session_state.get("scope_mode", "Município selecionado"),
        "eixo_analise": st.session_state.get("eixo_analise", "Integrado"),
        "limite_capitais": int(st.session_state.get("limite_capitais", 1)),
    }


def onboarding() -> None:
    st.title("🛰️ Geo Analytics")
    st.subheader("Transforme dados públicos em insumos analíticos para ativos urbanos")
    st.info("Nenhuma base analítica foi gerada ainda. Siga o fluxo abaixo para iniciar.")
    cols = st.columns(4)
    steps = [
        ("1️⃣", "ETL e APIs", "Executar APIs ativas"),
        ("2️⃣", "ETL e APIs", "Gerar tabelas analíticas"),
        ("3️⃣", "IA e Sugestões", "Analisar bases e sugerir dados"),
        ("4️⃣", "Dashboard", "Ver mapa, KPIs e intervenções"),
    ]
    for c, (icon, title, desc) in zip(cols, steps):
        with c:
            st.markdown(f"### {icon} {title}")
            st.write(desc)
    st.markdown("---")
    st.write("A aplicação mantém rastreabilidade no banco SQLite local e gera tabelas para Power BI, dashboard e avaliação acadêmica.")


def page_home(params: Dict[str, Any]) -> None:
    if not table_exists("dim_ativo"):
        onboarding()
        return
    st.title("🛰️ Geo Analytics")
    st.caption("Arquitetura local para análise de ativos urbanos com dados públicos, governança e IA de apoio")
    cols = st.columns(4)
    dim = read_table("dim_ativo")
    sug = read_table("fato_intervencoes_sugeridas")
    cen = read_table("fato_cenario_energia")
    with cols[0]: st.metric("Ativos", len(dim))
    with cols[1]: st.metric("Sugestões técnicas", len(sug))
    with cols[2]: st.metric("Economia R$/ano", f"R$ {cen.get('economia_rs_ano', pd.Series(dtype=float)).sum():,.0f}".replace(",", "."))
    with cols[3]: st.metric("Tabelas no banco", len(list_tables()))
    st.subheader("Eventos recentes")
    ev = read_table("events").tail(10)
    st.dataframe(ev, width="stretch", hide_index=True)


def priority_color(p: str) -> List[int]:
    p = str(p).upper()
    if p == "ALTA":
        return [220, 38, 38, 210]
    if p in ["MÉDIA", "MEDIA"]:
        return [234, 179, 8, 210]
    return [34, 197, 94, 210]


def page_dashboard(params: Dict[str, Any]) -> None:
    if not table_exists("dim_ativo"):
        onboarding()
        return
    st.title("📊 Dashboard")
    dim = read_table("dim_ativo")
    prox = read_table("fato_acidente_proximidade")
    cen = read_table("fato_cenario_energia")
    sug = read_table("fato_intervencoes_sugeridas")
    mat = read_table("ai_materialized_columns")

    c1, c2, c3, c4, c5 = st.columns(5)
    with c1: st.metric("Ativos", len(dim))
    with c2: st.metric("Com coordenadas", int(dim[["latitude", "longitude"]].dropna().shape[0]) if {"latitude", "longitude"}.issubset(dim.columns) else 0)
    with c3: st.metric("Prioridade alta", int((cen.get("nivel_prioridade", pd.Series(dtype=str)) == "ALTA").sum()))
    with c4: st.metric("Acidentes próximos", int(prox.get("acidentes_300m", pd.Series(dtype=float)).sum()))
    with c5: st.metric("Economia R$/ano", f"R$ {cen.get('economia_rs_ano', pd.Series(dtype=float)).sum():,.0f}".replace(",", "."))

    if not cen.empty and "modo_prioridade" in cen.columns:
        modos = ", ".join(sorted(set(cen["modo_prioridade"].dropna().astype(str))))
        if "sem_acidentes_reais" in modos:
            st.info("Prioridade calculada por triagem energética/cadastral e contexto territorial, pois não há base real de acidentes georreferenciada no recorte. O modelo não inventa acidentes.")
        else:
            st.success("Prioridade considera base real de acidentes georreferenciada, quando disponível no recorte.")

    st.markdown("🔴 Alta &nbsp;&nbsp; 🟡 Média &nbsp;&nbsp; 🟢 Baixa", unsafe_allow_html=True)
    map_df = dim.copy()
    if not sug.empty and "id_ativo" in map_df.columns:
        map_df = map_df.merge(sug[["id_ativo", "intervencao_sugerida", "justificativa", "categoria_intervencao", "origem_sugestao"]], on="id_ativo", how="left")
    if not cen.empty and "id_ativo" in map_df.columns:
        cols = [c for c in ["id_ativo", "nivel_prioridade", "economia_rs_ano", "payback_anos", "indice_prioridade", "modo_prioridade", "motivo_prioridade", "base_acidentes_validada"] if c in cen.columns]
        map_df = map_df.merge(cen[cols], on="id_ativo", how="left", suffixes=("", "_cen"))
        if "nivel_prioridade_cen" in map_df.columns:
            map_df["nivel_prioridade"] = map_df["nivel_prioridade"].fillna(map_df["nivel_prioridade_cen"])
    map_df = map_df.dropna(subset=["latitude", "longitude"])
    if not map_df.empty and pdk is not None:
        map_df["cor_rgb"] = map_df.get("nivel_prioridade", "BAIXA").fillna("BAIXA").apply(priority_color)
        map_df["justificativa_curta"] = map_df.get("justificativa", "").fillna("").apply(lambda x: shorten(x, 120))
        map_df["intervencao_curta"] = map_df.get("intervencao_sugerida", "").fillna("").apply(lambda x: shorten(x, 100))
        view = pdk.ViewState(latitude=float(params["geo"]["centro_lat"]), longitude=float(params["geo"]["centro_lon"]), zoom=11, pitch=0)
        layer = pdk.Layer(
            "ScatterplotLayer",
            data=map_df,
            get_position="[longitude, latitude]",
            get_radius=90,
            get_fill_color="cor_rgb",
            pickable=True,
            opacity=0.85,
        )
        tooltip = {
            "html": """
            <div style='max-width:320px; word-wrap:break-word;'>
            <b>{nome_ativo}</b><br/>
            <b>Tipo:</b> {tipo_ativo}<br/>
            <b>Prioridade:</b> {nivel_prioridade}<br/>
            <b>Sugestão:</b> {intervencao_curta}<br/>
            <b>Justificativa:</b> {justificativa_curta}<br/>
            <b>Economia R$/ano:</b> {economia_rs_ano}<br/>
            <b>Modo:</b> {modo_prioridade}<br/>
            <b>Validação:</b> humana obrigatória
            </div>
            """,
            "style": {"backgroundColor": "#111827", "color": "white", "fontSize": "12px"},
        }
        st.pydeck_chart(pdk.Deck(layers=[layer], initial_view_state=view, tooltip=tooltip), width="stretch")
    else:
        st.info("Mapa indisponível: gere ativos com coordenadas válidas ou instale pydeck.")

    if not prox.empty and "fonte_acidentes" in prox.columns:
        fontes = prox["fonte_acidentes"].dropna().astype(str).unique().tolist()
        if "sem_base_real" in fontes or "fallback_demonstrativo" in fontes:
            st.warning("Atenção: a análise de acidentes está sem base real validada ou usa contingência. O ranking deve ser lido como prova de arquitetura, não como decisão operacional.")

    sens = read_table("fato_sensibilidade_energia")
    if not sens.empty:
        st.subheader("Sensibilidade da economia energética")
        st.dataframe(sens, width="stretch", hide_index=True)

    ipm = read_table("fato_metricas_ip")
    rankcap = read_table("fato_ranking_capitais")
    if not ipm.empty:
        st.subheader("Métricas de IP e ativos urbanos")
        st.caption("IP = Iluminação Pública. Métrica baseada em pontos reais mapeados no OSM/Overpass; não substitui inventário oficial municipal.")
        st.dataframe(ipm.sort_values("economia_total_rs_ano", ascending=False), width="stretch", hide_index=True)
    if not rankcap.empty and len(rankcap) > 1:
        st.subheader("Ranking comparativo de capitais")
        st.dataframe(rankcap[[c for c in ["ranking_geral","municipio","uf","ativos_total","pontos_ip_mapeados","semaforos_mapeados","economia_total_rs_ano","score_comparativo","observacao"] if c in rankcap.columns]].head(27), width="stretch", hide_index=True)

    st.subheader("Ranking de sugestões técnicas")
    if sug.empty:
        st.info("Nenhuma sugestão técnica gerada. Vá em IA e Sugestões > Analisar bases e sugerir/processar dados.")
    else:
        merge_cols = [c for c in ["id_ativo", "indice_prioridade", "economia_rs_ano", "modo_prioridade", "motivo_prioridade", "base_acidentes_validada"] if c in cen.columns]
        show = sug.merge(cen[merge_cols], on="id_ativo", how="left") if (not cen.empty and merge_cols) else sug
        if "indice_prioridade" in show.columns:
            show = show.sort_values(by=["indice_prioridade"], ascending=[False])
        st.dataframe(show, width="stretch", hide_index=True)

    st.subheader("Colunas sugeridas pelo usuário já aplicadas")
    if mat.empty:
        st.caption("Nenhuma coluna sugerida foi materializada ainda.")
    else:
        st.dataframe(mat.tail(20), width="stretch", hide_index=True)


def page_etl(params: Dict[str, Any]) -> None:
    st.title("🔄 ETL e APIs")
    st.caption("Cadastre fontes, execute coletas e gere as tabelas analíticas.")

    with st.expander("Premissas usadas na geração analítica", expanded=False):
        st.json({k: v for k, v in params.items() if k != "geo"} | {"geo": params["geo"]})

    st.subheader("Execução")
    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("▶️ Executar APIs ativas", type="primary"):
            with st.spinner("Executando fontes públicas..."):
                execute_active_apis(params)
            st.success(st.session_state.get("last_api_run", "Execução concluída."))
    with c2:
        if st.button("🧱 Gerar tabelas analíticas"):
            if st.session_state.get("building_tables"):
                st.warning("Geração já em andamento. Aguarde.")
            else:
                st.session_state["building_tables"] = True
                try:
                    with st.spinner("Gerando tabelas analíticas..."):
                        build_analytic_tables(params)
                    st.success(st.session_state.get("last_analytic_build", "Tabelas geradas."))
                finally:
                    st.session_state["building_tables"] = False
    with c3:
        if st.button("📤 Exportar tudo para Power BI"):
            path, erros = export_all_tables()
            if erros:
                st.warning("Exportação parcial. Verifique os eventos.")
                st.write(erros)
            else:
                st.success(f"Exportado em: {path}")
    if "last_api_run" in st.session_state:
        st.caption("Última execução de APIs: " + st.session_state["last_api_run"])
    if "last_analytic_build" in st.session_state:
        st.caption("Última geração analítica: " + st.session_state["last_analytic_build"])

    st.subheader("APIs cadastradas")
    apis = read_table("api_sources")
    st.dataframe(apis, width="stretch", hide_index=True)

    with st.expander("➕ Cadastrar nova API", expanded=False):
        with st.form("new_api"):
            nome = st.text_input("Nome da fonte")
            tipo = st.selectbox("Tipo", ["ibge_municipios", "osm_ativos", "prf_acidentes", "aneel_tarifas", "dados_gov", "custom"])
            url = st.text_input("URL")
            parametros = st.text_area("Parâmetros JSON", value="{}")
            ativa = st.checkbox("Ativa", value=True)
            obs = st.text_area("Observação")
            if st.form_submit_button("Salvar API"):
                with conn() as c:
                    c.execute(
                        "INSERT INTO api_sources (nome, tipo, url, parametros_json, ativa, observacao, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (nome, tipo, url, parametros, int(ativa), obs, now_iso(), now_iso()),
                    )
                st.success("API cadastrada.")
                st.rerun()

    with st.expander("✏️ Editar ou excluir API", expanded=False):
        if apis.empty:
            st.info("Nenhuma API cadastrada.")
        else:
            api_id = st.selectbox("Selecione", apis["id"].tolist(), format_func=lambda x: apis.loc[apis["id"] == x, "nome"].iloc[0])
            row = apis[apis["id"] == api_id].iloc[0]
            with st.form("edit_api"):
                nome = st.text_input("Nome", value=row["nome"])
                tipo = st.text_input("Tipo", value=row["tipo"])
                url = st.text_input("URL", value=row.get("url") or "")
                parametros = st.text_area("Parâmetros JSON", value=row.get("parametros_json") or "{}")
                ativa = st.checkbox("Ativa", value=bool(row.get("ativa", 1)))
                obs = st.text_area("Observação", value=row.get("observacao") or "")
                if st.form_submit_button("Atualizar API"):
                    with conn() as c:
                        c.execute("UPDATE api_sources SET nome=?, tipo=?, url=?, parametros_json=?, ativa=?, observacao=?, updated_at=? WHERE id=?", (nome, tipo, url, parametros, int(ativa), obs, now_iso(), int(api_id)))
                    st.success("API atualizada.")
                    st.rerun()
            if st.button("🗑️ Excluir API"):
                st.session_state["confirm_delete_api"] = int(api_id)
            if st.session_state.get("confirm_delete_api") == int(api_id):
                st.warning(f"Confirmar exclusão da API '{row['nome']}'?")
                cc1, cc2 = st.columns(2)
                with cc1:
                    if st.button("✅ Confirmar exclusão"):
                        with conn() as c:
                            c.execute("DELETE FROM api_sources WHERE id=?", (int(api_id),))
                        st.session_state.pop("confirm_delete_api", None)
                        st.rerun()
                with cc2:
                    if st.button("❌ Cancelar"):
                        st.session_state.pop("confirm_delete_api", None)
                        st.rerun()

    st.subheader("Últimas execuções")
    runs = read_table("api_runs")
    st.dataframe(runs.tail(20), width="stretch", hide_index=True)


def page_database(params: Dict[str, Any]) -> None:
    st.title("🗄️ Banco Local")
    tabs = list_tables()
    if tabs.empty:
        st.info("🗄️ Banco ainda vazio. Vá em ETL e APIs > Executar APIs ativas > Gerar tabelas analíticas.")
        return
    c1, c2 = st.columns([2, 1])
    with c1:
        tabela = st.selectbox("Tabela", tabs["tabela"].tolist())
    with c2:
        limit = st.number_input("Limite", min_value=10, max_value=100000, value=500, step=100)
    df = read_table(tabela, limit=int(limit))
    st.caption(f"{tabela}: {len(df)} linhas exibidas")
    st.dataframe(df, width="stretch", hide_index=True)
    csv = df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")
    st.download_button("Baixar CSV da tabela", csv, file_name=f"{tabela}.csv", mime="text/csv")
    if DB_PATH.exists():
        st.download_button("Baixar banco SQLite", DB_PATH.read_bytes(), file_name="geo_analytics.db")


def page_ai(params: Dict[str, Any]) -> None:
    st.title("🤖 IA e Sugestões")
    settings = read_ai_settings()
    if "hw_profile" not in st.session_state:
        st.session_state["hw_profile"] = detect_hardware_profile()
    profile = st.session_state["hw_profile"]

    status = "🟢 IA ativa" if settings.get("enabled") and settings.get("provider") == "ollama" else "⚪ Regras locais ativas"
    st.info(status + f" — Modelo configurado: {settings.get('model')}")
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        if st.button("Ativar IA"):
            settings["provider"] = "ollama"
            settings["enabled"] = True
            save_ai_settings(settings)
            st.success("IA ativada.")
            st.rerun()
    with col2:
        if st.button("Desativar IA"):
            settings["provider"] = "rules"
            settings["enabled"] = False
            save_ai_settings(settings)
            st.success("IA desativada. Regras locais em uso.")
            st.rerun()
    with col3:
        if st.button("Iniciar Ollama agora"):
            ok, msg = start_ollama()
            (st.success if ok else st.error)(msg)
    with col4:
        if st.button("Testar IA"):
            ok, msg = ollama_generate("Responda apenas: Geo Analytics IA ativa.", settings, timeout=45)
            (st.success if ok else st.error)(msg)

    with st.expander("Hardware e modelo", expanded=False):
        st.json(profile)
        c1, c2 = st.columns(2)
        with c1:
            if st.button("Usar modelo sugerido"):
                settings["model"] = profile["modelo_sugerido"]
                save_ai_settings(settings)
                st.success("Modelo sugerido aplicado.")
                st.rerun()
        with c2:
            if st.button("🔄 Redetectar hardware"):
                st.session_state["hw_profile"] = detect_hardware_profile()
                st.rerun()

    with st.expander("Configurar IA", expanded=False):
        with st.form("ai_settings_form"):
            provider = st.selectbox("Provider", ["rules", "ollama"], index=0 if settings.get("provider") == "rules" else 1)
            enabled = st.checkbox("IA ativa", value=bool(settings.get("enabled")))
            autostart = st.checkbox("Iniciar Ollama junto com app", value=bool(settings.get("autostart_ollama")))
            endpoint = st.text_input("Endpoint", value=settings.get("endpoint"))
            model = st.text_input("Modelo", value=settings.get("model"))
            temp = st.slider("Temperatura", 0.0, 1.0, float(settings.get("temperature", 0.1)), step=0.05)
            prompt = st.text_area("Prompt do sistema", value=settings.get("system_prompt") or "", height=120)
            if st.form_submit_button("Salvar configuração"):
                save_ai_settings({"provider": provider, "enabled": enabled, "autostart_ollama": autostart, "endpoint": endpoint, "model": model, "temperature": temp, "system_prompt": prompt})
                st.success("Configuração salva.")
                st.rerun()

    st.subheader("Gerar sugestões de dados")
    texto = st.text_area("Descreva a coluna/insumo que você quer", placeholder="Ex.: quero uma coluna com resumo da sugestão técnica do semáforo no mapa")
    c1, c2 = st.columns(2)
    with c1:
        if st.button("➕ Sugerir coluna a partir do texto"):
            if not texto.strip():
                st.warning("Digite uma solicitação.")
            else:
                s = suggest_column_from_text(texto, use_ai=bool(settings.get("enabled") and settings.get("provider") == "ollama"))
                insert_ai_suggestion(s)
                st.success(f"Sugestão criada: {s['nome_coluna']}")
                st.rerun()
    with c2:
        if st.button("🧠 Analisar bases e sugerir/processar dados", type="primary"):
            with st.spinner("Analisando tabelas e materializando colunas úteis..."):
                count, msgs = analyze_bases_and_suggest(params)
            st.success(f"{count} colunas processadas.")
            for m in msgs:
                st.caption(m)

    st.subheader("CRUD de colunas sugeridas")
    sug = read_table("ai_suggested_columns")
    if sug.empty:
        st.info("Nenhuma sugestão cadastrada.")
    else:
        st.dataframe(sug.tail(50), width="stretch", hide_index=True)
        ids = sug["id"].tolist()
        sid = st.selectbox("Selecionar sugestão", ids, format_func=lambda x: f"#{x} - {sug.loc[sug['id']==x,'nome_coluna'].iloc[0]}")
        row = sug[sug["id"] == sid].iloc[0].to_dict()
        with st.expander("Editar sugestão selecionada", expanded=True):
            with st.form("edit_suggestion"):
                nome_col = st.text_input("Nome da coluna", value=row["nome_coluna"])
                tabela_alvo = st.text_input("Tabela alvo", value=row.get("tabela_alvo") or "dim_ativo")
                descricao = st.text_area("Descrição", value=row.get("descricao") or "")
                tipo_dado = st.selectbox("Tipo de dado", ["texto", "numero", "coordenada", "formula", "data", "booleano", "outro"], index=["texto", "numero", "coordenada", "formula", "data", "booleano", "outro"].index(row.get("tipo_dado") if row.get("tipo_dado") in ["texto", "numero", "coordenada", "formula", "data", "booleano", "outro"] else "texto"))
                regra = st.text_area("Regra/fórmula", value=row.get("regra_formula") or "")
                fonte = st.text_input("Fonte sugerida", value=row.get("fonte_sugerida") or "")
                status = st.selectbox("Status", ["sugerida", "aprovada", "aplicada", "descartada"], index=["sugerida", "aprovada", "aplicada", "descartada"].index(row.get("status") if row.get("status") in ["sugerida", "aprovada", "aplicada", "descartada"] else "sugerida"))
                if st.form_submit_button("Salvar alteração"):
                    with conn() as c:
                        c.execute("UPDATE ai_suggested_columns SET nome_coluna=?, tabela_alvo=?, descricao=?, tipo_dado=?, regra_formula=?, fonte_sugerida=?, status=? WHERE id=?", (safe_slug(nome_col, 48), tabela_alvo, descricao, tipo_dado, regra, fonte, status, int(sid)))
                    st.success("Sugestão atualizada.")
                    st.rerun()
            b1, b2, b3 = st.columns(3)
            with b1:
                if st.button("✅ Materializar coluna"):
                    ok, msg = materialize_suggested_column(row)
                    (st.success if ok else st.warning)(msg)
                    if ok: st.rerun()
            with b2:
                if st.button("🗑️ Excluir sugestão"):
                    st.session_state["confirm_delete_suggestion"] = int(sid)
            with b3:
                if st.button("🚫 Descartar"):
                    with conn() as c:
                        c.execute("UPDATE ai_suggested_columns SET status='descartada' WHERE id=?", (int(sid),))
                    st.rerun()
            if st.session_state.get("confirm_delete_suggestion") == int(sid):
                st.warning("Confirmar exclusão da sugestão?")
                d1, d2 = st.columns(2)
                with d1:
                    if st.button("Confirmar excluir sugestão"):
                        with conn() as c:
                            c.execute("DELETE FROM ai_suggested_columns WHERE id=?", (int(sid),))
                        st.session_state.pop("confirm_delete_suggestion", None)
                        st.rerun()
                with d2:
                    if st.button("Cancelar exclusão"):
                        st.session_state.pop("confirm_delete_suggestion", None)
                        st.rerun()


def page_upload(params: Dict[str, Any]) -> None:
    st.title("📥 Upload e Ingestão")
    st.write("Importe bases municipais reais: inventários de ativos, contratos ou sinistros/acidentes com coordenadas.")
    file = st.file_uploader("Envie CSV ou Excel", type=["csv", "xlsx", "xls"])
    if not file:
        st.info("Para acidentes municipais, o ideal é uma planilha real da SMTT/BAT com latitude, longitude, data, feridos/mortos ou gravidade. O app não gera sinistros fictícios no modo publicação.")
        return
    try:
        if file.name.lower().endswith(".csv"):
            df = pd.read_csv(file)
        else:
            df = pd.read_excel(file)
    except Exception as e:
        st.error(f"Falha ao ler arquivo: {e}")
        return
    st.subheader("Prévia")
    st.dataframe(df.head(100), width="stretch", hide_index=True)
    table_name = st.text_input("Nome da tabela", value=f"stg_upload_{safe_slug(Path(file.name).stem)}")
    tipo_ingestao = st.selectbox("Como deseja usar esta base?", ["Somente salvar tabela", "Ingerir como ativos urbanos", "Ingerir como acidentes/sinistros reais"])
    cols = [""] + df.columns.tolist()
    lat_col = st.selectbox("Coluna latitude", cols)
    lon_col = st.selectbox("Coluna longitude", cols)
    validas = 0
    if lat_col and lon_col:
        lat = coerce_float_series(df[lat_col])
        lon = coerce_float_series(df[lon_col])
        validas = int((lat.notna() & lon.notna()).sum())
        st.caption(f"🔍 {validas} de {len(df)} linhas com coordenadas válidas.")
        if validas == 0:
            st.error("Nenhuma coordenada válida encontrada. Verifique o formato numérico das colunas.")
    if tipo_ingestao == "Ingerir como acidentes/sinistros reais":
        st.markdown("**Mapeamento opcional de campos de sinistro**")
        data_col = st.selectbox("Coluna data", cols)
        tipo_col = st.selectbox("Coluna tipo/descrição do acidente", cols)
        mortos_col = st.selectbox("Coluna mortos/óbitos", cols)
        feridos_col = st.selectbox("Coluna feridos/vítimas", cols)
    else:
        data_col = tipo_col = mortos_col = feridos_col = ""

    if st.button("Ingerir base"):
        write_table(table_name, df)
        if tipo_ingestao in ["Ingerir como ativos urbanos", "Ingerir como acidentes/sinistros reais"] and (not lat_col or not lon_col or validas == 0):
            st.error("Não é possível ingerir como base geográfica sem latitude e longitude válidas.")
            return
        if tipo_ingestao == "Ingerir como ativos urbanos":
            assets = pd.DataFrame()
            assets["id_ativo"] = [f"UP-{i+1:05d}" for i in range(len(df))]
            assets["municipio"] = params["municipio"]
            assets["uf"] = params["uf"]
            assets["tipo_ativo"] = "upload_usuario"
            assets["nome_ativo"] = df.astype(str).agg(" | ".join, axis=1).apply(lambda x: shorten(x, 80))
            assets["latitude"] = coerce_float_series(df[lat_col])
            assets["longitude"] = coerce_float_series(df[lon_col])
            assets["fonte"] = f"Upload real: {file.name}"
            assets["osm_id"] = None
            assets["tags_json"] = "{}"
            assets = validate_geo(assets, params["geo"], filter_out=params.get("filter_geo", True))
            existing = read_table("stg_osm_ativos") if table_exists("stg_osm_ativos") else pd.DataFrame()
            if not existing.empty:
                assets = pd.concat([existing, assets], ignore_index=True)
            write_table("stg_osm_ativos", assets)
            st.success(f"Base salva e {len(assets)} ativos totais disponíveis para modelagem.")
        elif tipo_ingestao == "Ingerir como acidentes/sinistros reais":
            acc = pd.DataFrame()
            acc["id_acidente"] = [f"UPACC-{i+1:05d}" for i in range(len(df))]
            acc["ano"] = params["ano"]
            acc["uf"] = params["uf"]
            acc["municipio"] = params["municipio"]
            acc["latitude"] = coerce_float_series(df[lat_col])
            acc["longitude"] = coerce_float_series(df[lon_col])
            acc["data"] = df[data_col].astype(str) if data_col else ""
            acc["tipo_acidente"] = df[tipo_col].astype(str) if tipo_col else "Sinistro municipal importado"
            acc["mortos"] = pd.to_numeric(df[mortos_col], errors="coerce").fillna(0) if mortos_col else 0
            acc["feridos"] = pd.to_numeric(df[feridos_col], errors="coerce").fillna(0) if feridos_col else 0
            acc["fonte"] = f"Upload municipal real: {file.name}"
            acc["url_fonte"] = "upload_usuario"
            acc["status_fonte"] = "real_municipal_upload"
            acc = acc.dropna(subset=["latitude", "longitude"])
            acc = validate_geo(acc, params["geo"], filter_out=params.get("filter_geo", True))
            existing = read_table("stg_prf_acidentes") if table_exists("stg_prf_acidentes") else pd.DataFrame()
            if not existing.empty:
                existing = existing[~existing.get("status_fonte", "").astype(str).str.contains("fallback", case=False, na=False)] if "status_fonte" in existing.columns else existing
                acc = pd.concat([existing, acc], ignore_index=True)
            write_table("stg_prf_acidentes", acc)
            st.success(f"Base salva e {len(acc)} acidentes/sinistros reais disponíveis para modelagem.")
        else:
            st.success("Base salva como tabela local.")
        with conn() as c:
            c.execute("INSERT INTO uploaded_datasets (ts, nome_original, tabela_destino, linhas, colunas, latitude_col, longitude_col, ingerido_como_ativo) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (now_iso(), file.name, table_name, len(df), len(df.columns), lat_col, lon_col, int(tipo_ingestao != "Somente salvar tabela")))
        log_event("upload", "ingest", f"{file.name} -> {table_name} ({tipo_ingestao})")
        st.info("Gere novamente as tabelas analíticas para atualizar o dashboard.")


def generate_public_site(params: Dict[str, Any]) -> Tuple[Path, str]:
    """Gera site estático simples compatível com GitHub Pages em /docs."""
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    (PUBLIC_DIR / "data").mkdir(parents=True, exist_ok=True)
    dim = read_table("dim_ativo")
    cen = read_table("fato_cenario_energia")
    prox = read_table("fato_acidente_proximidade")
    sug = read_table("fato_intervencoes_sugeridas")
    sens = read_table("fato_sensibilidade_energia")
    gov = read_table("governanca_lgpd")
    for name, df in [("dim_ativo", dim), ("fato_cenario_energia", cen), ("fato_acidente_proximidade", prox), ("fato_intervencoes_sugeridas", sug), ("fato_sensibilidade_energia", sens), ("governanca_lgpd", gov)]:
        df.to_json(PUBLIC_DIR / "data" / f"{name}.json", orient="records", force_ascii=False, indent=2)
        df.to_csv(PUBLIC_DIR / "data" / f"{name}.csv", index=False, encoding="utf-8-sig")
    ativos = len(dim)
    econ = float(cen.get("economia_rs_ano", pd.Series(dtype=float)).sum() or 0)
    acidentes_status = "não disponível"
    if not prox.empty and "fonte_acidentes" in prox.columns:
        acidentes_status = ", ".join(sorted(set(prox["fonte_acidentes"].astype(str))))
    rows_html = ""
    if not sug.empty:
        for _, r in sug.head(25).iterrows():
            rows_html += "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                html_lib.escape(str(r.get('id_ativo',''))),
                html_lib.escape(str(r.get('tipo_ativo',''))),
                html_lib.escape(str(r.get('nivel_prioridade',''))),
                html_lib.escape(str(r.get('intervencao_sugerida',''))),
            )
    municipio = html_lib.escape(str(params.get('municipio','')))
    uf = html_lib.escape(str(params.get('uf','')))
    index = f"""<!doctype html><html lang='pt-br'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>
<title>Geo Analytics — Dados públicos para ativos urbanos</title>
<style>body{{font-family:Arial,sans-serif;margin:0;background:#0b1020;color:#f8fafc}}header{{padding:42px;background:#111827}}main{{max-width:1100px;margin:auto;padding:28px}}.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px}}.card{{background:#172033;border:1px solid #2b3a55;border-radius:14px;padding:20px}}.n{{font-size:34px;font-weight:700}}table{{width:100%;border-collapse:collapse;background:#111827}}td,th{{border:1px solid #334155;padding:8px;text-align:left}}a{{color:#38bdf8}}.warn{{background:#451a1a;padding:16px;border-radius:10px}}</style></head>
<body><header><h1>Geo Analytics</h1><p>Arquitetura analítica de baixo custo e governada para ativos urbanos com dados públicos.</p></header><main>
<section class='cards'><div class='card'><b>Município</b><div class='n'>{municipio}/{uf}</div></div><div class='card'><b>Ativos coletados</b><div class='n'>{ativos}</div></div><div class='card'><b>Economia teórica anual</b><div class='n'>R$ {econ:,.0f}</div></div><div class='card'><b>Fonte acidentes</b><div class='n' style='font-size:20px'>{html_lib.escape(acidentes_status)}</div></div></section>
<p class='warn'><b>Uso responsável:</b> os resultados são diagnóstico preliminar. OSM não substitui inventário oficial; economia energética é cenário parametrizado; sugestões exigem validação técnica humana.</p>
<h2>Ranking preliminar de intervenções</h2><table><thead><tr><th>Ativo</th><th>Tipo</th><th>Prioridade</th><th>Sugestão</th></tr></thead><tbody>{rows_html}</tbody></table>
<h2>Arquivos abertos</h2><p>Os dados exportados ficam na pasta <code>docs/data</code>, em CSV e JSON, para auditoria, reuso e publicação no GitHub Pages.</p>
<h2>Referência metodológica</h2><p>Baseado em Design Science Research, governança de dados, LGPD, dados públicos abertos e Business Intelligence.</p>
</main></body></html>"""
    (PUBLIC_DIR / "index.html").write_text(index, encoding="utf-8")
    return PUBLIC_DIR, f"Site público gerado em {PUBLIC_DIR}"


def page_publicacao(params: Dict[str, Any]) -> None:
    st.title("🌐 Publicação pública / GitHub Pages")
    st.write("Gere uma página estática em `docs/` com dados abertos, resumo metodológico e arquivos CSV/JSON. Depois publique o repositório no GitHub Pages apontando para a pasta `/docs`.")
    if st.button("Gerar site público em /docs", type="primary"):
        path, msg = generate_public_site(params)
        st.success(msg)
        st.code(str(path))
    if (PUBLIC_DIR / "index.html").exists():
        st.markdown(f"Arquivo gerado: `{PUBLIC_DIR / 'index.html'}`")
        st.download_button("Baixar index.html", (PUBLIC_DIR / "index.html").read_bytes(), file_name="index.html", mime="text/html")
    st.subheader("Passos no GitHub")
    st.markdown("""
1. Crie um repositório público chamado, por exemplo, `geo-analytics`.
2. Envie todos os arquivos do projeto, incluindo a pasta `docs/`.
3. No GitHub, vá em **Settings > Pages**.
4. Em **Build and deployment**, selecione **Deploy from a branch**.
5. Escolha a branch `main` e a pasta `/docs`.
6. Aguarde o link público ser gerado.
""")


def page_validacao(params: Dict[str, Any]) -> None:
    st.title("✅ Validação externa")
    st.write("Use esta página para coletar avaliação de especialistas e reforçar a etapa Evaluation do Design Science Research.")
    with st.form("expert_validation_form"):
        perfil = st.selectbox("Perfil do avaliador", ["Engenharia de tráfego", "Gestão pública", "Dados/Governança", "Energia/Iluminação", "Outro"])
        instituicao = st.text_input("Instituição ou setor (opcional)")
        utilidade = st.slider("Utilidade do artefato", 1, 5, 4)
        clareza = st.slider("Clareza dos indicadores", 1, 5, 4)
        rastreabilidade = st.slider("Rastreabilidade e governança", 1, 5, 4)
        aplicabilidade = st.slider("Aplicabilidade em município real", 1, 5, 4)
        confiabilidade = st.slider("Confiabilidade para diagnóstico preliminar", 1, 5, 3)
        observacao = st.text_area("Observações do avaliador")
        if st.form_submit_button("Salvar avaliação"):
            with conn() as c:
                c.execute("INSERT INTO expert_validations (ts, perfil, instituicao, utilidade, clareza, rastreabilidade, aplicabilidade, confiabilidade, observacao) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (now_iso(), perfil, instituicao, utilidade, clareza, rastreabilidade, aplicabilidade, confiabilidade, observacao))
            st.success("Avaliação registrada.")
            st.rerun()
    vals = read_table("expert_validations")
    if not vals.empty:
        st.subheader("Avaliações registradas")
        st.dataframe(vals, width="stretch", hide_index=True)
        st.download_button("Baixar validações CSV", vals.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"), file_name="validacao_especialistas.csv", mime="text/csv")
    proto = read_table("validation_protocol")
    if not proto.empty:
        st.subheader("Protocolo DSR de avaliação")
        st.dataframe(proto, width="stretch", hide_index=True)

def page_references(params: Dict[str, Any]) -> None:
    st.title("📚 Referências e enquadramento")
    st.markdown(
        """
        **Geo Analytics** foi estruturado como artefato técnico-acadêmico inspirado em uma arquitetura analítica de baixo custo para ativos urbanos.  
        O caso de uso principal é a sinalização semafórica, mas o modelo também aceita iluminação pública, mobiliário urbano e bases municipais importadas.

        **Base metodológica:** Design Science Research, governança de dados, dados públicos abertos, LGPD, BI e análise territorial.

        **Fontes públicas previstas:** IBGE Localidades, PRF Dados Abertos, ANEEL Dados Abertos, OpenStreetMap/Overpass, Dados.gov.br e bases municipais.

        **Acidentes/sinistros:** se a PRF não retornar registros georreferenciados no recorte urbano, o dashboard não cria acidentes fictícios. Use a aba Upload/Ingestão para importar base municipal real da SMTT/BAT, boletim validado ou planilha oficial obtida por convênio, portal ou LAI.

**Métricas de IP e capitais:** o app permite análise comparativa das capitais brasileiras e calcula indicadores de iluminação pública a partir de pontos reais do OSM/Overpass, sempre marcando que a fonte aberta não substitui inventário oficial.

        **Uso responsável:** as sugestões são preliminares e devem ser validadas por equipe técnica, órgão competente e norma aplicável.
        """
    )
    refs = pd.DataFrame(
        [
            ["Artigo-base", "Arquitetura analítica de baixo custo para gestão semafórica urbana", "Referência conceitual do projeto"],
            ["Monografia", "Uso de novas tecnologias para tratamento e otimização de recursos públicos", "Referência acadêmica aplicada"],
            ["DSR", "Hevner et al.; Peffers et al.", "Construção e avaliação do artefato"],
            ["Governança", "DAMA-DMBOK; LGPD; LAI; Governo Digital", "Rastreabilidade, qualidade e conformidade"],
            ["BI", "Kimball; Few; Davenport e Harris", "Modelo dimensional e visualização executiva"],
        ],
        columns=["Eixo", "Referência", "Uso no Geo Analytics"],
    )
    st.dataframe(refs, width="stretch", hide_index=True)


def main() -> None:
    init_db()
    params = sidebar_params()
    settings = read_ai_settings()
    if settings.get("enabled") and settings.get("provider") == "ollama" and settings.get("autostart_ollama") and not st.session_state.get("ollama_autostart_checked"):
        start_ollama()
        st.session_state["ollama_autostart_checked"] = True

    pages = {
        "Início": page_home,
        "Dashboard": page_dashboard,
        "ETL e APIs": page_etl,
        "Banco Local": page_database,
        "IA e Sugestões": page_ai,
        "Upload/Ingestão": page_upload,
        "Validação externa": page_validacao,
        "Publicação pública": page_publicacao,
        "Referências": page_references,
    }
    page = st.sidebar.radio("Navegação", list(pages.keys()))
    pages[page](params)


if __name__ == "__main__":
    main()

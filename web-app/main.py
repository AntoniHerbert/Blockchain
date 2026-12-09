import asyncio
import os
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

SERVER_NAME = os.getenv("SERVER_NAME", "WEB-01")
COORDINATOR_URL = os.getenv("COORDINATOR_URL", "http://blockchain1:8000")
NODES = [
    {"name": "blockchain1", "role": "Coordenador", "url": os.getenv("NODE1_URL", "http://blockchain1:8000")},
    {"name": "blockchain2", "role": "Réplica", "url": os.getenv("NODE2_URL", "http://blockchain2:8000")},
    {"name": "blockchain3", "role": "Réplica", "url": os.getenv("NODE3_URL", "http://blockchain3:8000")},
]

app = FastAPI(title=f"Registro de Imóveis - {SERVER_NAME}")
templates = Jinja2Templates(directory="templates")


async def check_node_health(node: dict[str, str]) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(f"{node['url']}/health")
            online = resp.status_code == 200
    except Exception:
        online = False
    return {**node, "online": online}


async def get_nodes_status() -> list[dict[str, Any]]:
    return list(await asyncio.gather(*(check_node_health(n) for n in NODES)))


async def fetch_chain() -> tuple[list[dict[str, Any]], str | None]:
    async with httpx.AsyncClient(timeout=1.5) as client:
        for node in NODES:
            try:
                resp = await client.get(f"{node['url']}/chain")
                if resp.status_code == 200:
                    return resp.json()["chain"], node["name"]
            except Exception:
                continue
    return [], None


async def validate_all_nodes() -> list[dict[str, Any]]:
    async def _check(node: dict[str, str]) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                resp = await client.get(f"{node['url']}/validate")
                if resp.status_code == 200:
                    body = resp.json()
                    return {"node": node["name"], "online": True, "valid": body["valid"], "errors": body["errors"]}
        except Exception:
            pass
        return {"node": node["name"], "online": False, "valid": False, "errors": ["Nó indisponível."]}

    return list(await asyncio.gather(*(_check(n) for n in NODES)))


def extract_properties(chain: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    properties: dict[str, dict[str, Any]] = {}
    history: dict[str, list[dict[str, Any]]] = {}

    for block in chain:
        data = block.get("data", {})
        op = data.get("operacao")
        imovel_id = data.get("imovelId")

        if op == "CADASTRO" and imovel_id:
            properties[imovel_id] = {
                "imovelId": imovel_id,
                "endereco": data.get("endereco", ""),
                "proprietario": data.get("proprietario", ""),
                "dataRegistro": block.get("timestamp", ""),
            }
            history.setdefault(imovel_id, []).append({
                "bloco": block["index"],
                "timestamp": block["timestamp"],
                "operacao": "CADASTRO",
                "proprietario": data.get("proprietario", ""),
            })
        elif op == "TRANSFERENCIA" and imovel_id and imovel_id in properties:
            properties[imovel_id]["proprietario"] = data.get("novoProprietario", "")
            history.setdefault(imovel_id, []).append({
                "bloco": block["index"],
                "timestamp": block["timestamp"],
                "operacao": "TRANSFERENCIA",
                "proprietario": data.get("novoProprietario", ""),
            })

    return properties, history


@app.get("/health")
def health():
    return {"status": "online", "server": SERVER_NAME}


@app.get("/", response_class=HTMLResponse)
async def index(
    request: Request,
    msg: str | None = None,
    erro: str | None = None,
    historico: str | None = None,
    verificar: int = 0,
):
    nodes_status, (chain, source_node) = await asyncio.gather(get_nodes_status(), fetch_chain())
    properties, history_map = extract_properties(chain)
    validation_results = await validate_all_nodes() if verificar else None

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "server_name": SERVER_NAME,
            "source_node": source_node,
            "nodes_status": nodes_status,
            "properties": list(properties.values()),
            "selected_id": historico,
            "selected_history": history_map.get(historico, []) if historico else [],
            "chain": chain,
            "validation_results": validation_results,
            "msg": msg,
            "erro": erro,
        },
    )


@app.post("/imoveis")
async def create_property(
    imovelId: str = Form(...),
    endereco: str = Form(...),
    proprietario: str = Form(...),
):
    imovel_id = imovelId.strip()
    chain, _ = await fetch_chain()
    properties, _ = extract_properties(chain)

    if imovel_id in properties:
        return RedirectResponse(f"/?erro={quote(f'Imóvel {imovel_id} já cadastrado.')}", status_code=303)

    payload = {
        "operacao": "CADASTRO",
        "imovelId": imovel_id,
        "endereco": endereco.strip(),
        "proprietario": proprietario.strip(),
    }

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.post(f"{COORDINATOR_URL}/blocks", json=payload)
            if resp.status_code == 201:
                return RedirectResponse(f"/?msg={quote(f'Imóvel {imovel_id} cadastrado com sucesso!')}", status_code=303)
            detail = resp.json().get("detail", "Erro ao gravar bloco.")
            return RedirectResponse(f"/?erro={quote(detail)}", status_code=303)
    except Exception:
        return RedirectResponse(
            f"/?erro={quote('Escrita bloqueada: nó coordenador indisponível.')}",
            status_code=303,
        )


@app.post("/transferencias")
async def transfer_property(
    imovelId: str = Form(...),
    novoProprietario: str = Form(...),
):
    imovel_id = imovelId.strip()
    chain, _ = await fetch_chain()
    properties, _ = extract_properties(chain)

    if imovel_id not in properties:
        return RedirectResponse(f"/?erro={quote(f'Imóvel {imovel_id} não encontrado.')}", status_code=303)

    payload = {
        "operacao": "TRANSFERENCIA",
        "imovelId": imovel_id,
        "proprietarioAnterior": properties[imovel_id]["proprietario"],
        "novoProprietario": novoProprietario.strip(),
    }

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.post(f"{COORDINATOR_URL}/blocks", json=payload)
            if resp.status_code == 201:
                return RedirectResponse(
                    f"/?msg={quote(f'Propriedade de {imovel_id} transferida com sucesso!')}&historico={quote(imovel_id)}",
                    status_code=303,
                )
            detail = resp.json().get("detail", "Erro ao gravar bloco.")
            return RedirectResponse(f"/?erro={quote(detail)}", status_code=303)
    except Exception:
        return RedirectResponse(
            f"/?erro={quote('Escrita bloqueada: nó coordenador indisponível.')}",
            status_code=303,
        )
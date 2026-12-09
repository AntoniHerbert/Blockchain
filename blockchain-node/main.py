import asyncio
import os
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import Body, FastAPI, HTTPException

from blockchain import (
    build_next_block,
    calculate_hash,
    init_storage,
    load_chain,
    save_chain,
    validate_chain,
)

NODE_NAME = os.getenv("NODE_NAME", "blockchain-node")
ROLE = os.getenv("ROLE", "replica")  # "coordinator" ou "replica"
PEERS = [p.strip() for p in os.getenv("PEERS", "").split(",") if p.strip()]
COORDINATOR_URL = os.getenv("COORDINATOR_URL", "").strip()

write_lock = asyncio.Lock()


async def sync_from_coordinator() -> None:
    if ROLE != "replica" or not COORDINATOR_URL:
        return

    for _ in range(5):
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(f"{COORDINATOR_URL}/chain")
                if resp.status_code == 200:
                    remote_chain = resp.json()["chain"]
                    valid, _ = validate_chain(remote_chain)
                    if valid:
                        async with write_lock:
                            save_chain(remote_chain)
                        print(f"[{NODE_NAME}] Sincronizado com o coordenador ({len(remote_chain)} blocos).")
                        return
        except Exception:
            await asyncio.sleep(1)

    print(f"[{NODE_NAME}] Coordenador indisponivel na inicializacao; mantendo copia local.")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_storage()
    await sync_from_coordinator()
    yield


app = FastAPI(title=f"Blockchain Node - {NODE_NAME}", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "online", "node": NODE_NAME, "role": ROLE}


@app.get("/chain")
def get_chain():
    chain = load_chain()
    return {"node": NODE_NAME, "length": len(chain), "chain": chain}


@app.get("/validate")
def validate():
    chain = load_chain()
    valid, errors = validate_chain(chain)
    return {"node": NODE_NAME, "valid": valid, "errors": errors}


@app.post("/blocks", status_code=201)
async def create_block(data: dict[str, Any] = Body(...)):
    if ROLE != "coordinator":
        raise HTTPException(status_code=403, detail="Apenas o no coordenador aceita escritas.")

    async with write_lock:
        chain = load_chain()
        candidate = build_next_block(chain[-1], data)

        async with httpx.AsyncClient(timeout=2.0) as client:
            tasks = [client.post(f"{peer}/replicate", json=candidate) for peer in PEERS]
            results = await asyncio.gather(*tasks, return_exceptions=True)

        confirmations = sum(
            1 for r in results if isinstance(r, httpx.Response) and r.status_code in (200, 201)
        )

        # RD05: Coordenador + pelo menos 1 replica
        if confirmations < 1:
            raise HTTPException(
                status_code=503,
                detail="Maioria nao atingida. Escrita bloqueada e bloco descartado.",
            )

        chain.append(candidate)
        save_chain(chain)
        return {"message": "Bloco confirmado", "confirmations": confirmations + 1, "block": candidate}


@app.post("/replicate", status_code=201)
async def replicate_block(block: dict[str, Any] = Body(...)):
    if ROLE != "replica":
        raise HTTPException(status_code=403, detail="Apenas nos replicas recebem replicacao.")

    async with write_lock:
        chain = load_chain()
        last = chain[-1]

        if (
            block.get("index") != last["index"] + 1
            or block.get("previousHash") != last["hash"]
            or block.get("hash") != calculate_hash(block)
        ):
            raise HTTPException(status_code=400, detail="Bloco inconsistente com a cadeia local.")

        chain.append(block)
        save_chain(chain)
        return {"status": "replicated", "node": NODE_NAME, "index": block["index"]}
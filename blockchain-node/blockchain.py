import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA_FILE = Path(os.getenv("DATA_FILE", "/data/blockchain.json"))


def calculate_hash(block: dict[str, Any]) -> str:
    payload = {
        "index": block["index"],
        "timestamp": block["timestamp"],
        "data": block["data"],
        "previousHash": block["previousHash"],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def create_genesis_block() -> dict[str, Any]:
    block = {
        "index": 0,
        "timestamp": "2026-01-01T00:00:00Z",
        "data": {"operacao": "GENESIS", "descricao": "Bloco genese da blockchain"},
        "previousHash": "0",
    }
    block["hash"] = calculate_hash(block)
    return block


def init_storage() -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not DATA_FILE.exists():
        save_chain([create_genesis_block()])


def load_chain() -> list[dict[str, Any]]:
    init_storage()
    with DATA_FILE.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_chain(chain: list[dict[str, Any]]) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    with DATA_FILE.open("w", encoding="utf-8") as f:
        json.dump(chain, f, indent=2, ensure_ascii=False)


def build_next_block(last_block: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    block = {
        "index": last_block["index"] + 1,
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data": data,
        "previousHash": last_block["hash"],
    }
    block["hash"] = calculate_hash(block)
    return block


def validate_chain(chain: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not chain:
        return False, ["A blockchain esta vazia."]

    for i, block in enumerate(chain):
        if block.get("index") != i:
            errors.append(f"Bloco na posicao {i} possui index invalido ({block.get('index')}).")

        expected_hash = calculate_hash(block)
        if block.get("hash") != expected_hash:
            errors.append(f"Hash invalido no bloco {i}.")

        if i == 0:
            if block.get("previousHash") != "0":
                errors.append("Bloco genese com previousHash invalido.")
        else:
            if block.get("previousHash") != chain[i - 1].get("hash"):
                errors.append(f"Encadeamento quebrado entre os blocos {i - 1} e {i}.")

    return len(errors) == 0, errors
#!/usr/bin/env python3
"""Export Magical Hash L2 testnet state to a Reth-compatible genesis.json."""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

# Avoid broken local HTTP proxies when calling the public explorer API.
os.environ.setdefault("NO_PROXY", "*")
os.environ.setdefault("no_proxy", "*")

RPC = "https://l2-rpc.testnet.magicalhash.com"
EXPLORER_API = "https://l2-explorer.testnet.magicalhash.com/node-api/proxy/api/v2/addresses"
CHAIN_ID = 20250827
ZERO_STORAGE = "0x" + "0" * 64


def rpc(method: str, params: list) -> object:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(
        RPC,
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        out = json.load(resp)
    if "error" in out:
        raise RuntimeError(f"{method}: {out['error']}")
    return out["result"]


def fetch_explorer_addresses(max_pages: int = 20) -> list[str]:
    """Fetch ranked accounts from the Blockscout proxy API.

    Follows `next_page_params` returned by each response. Raises if a page fails
    so callers know the list is incomplete (never silently returns only page 1).
    """
    addrs: list[str] = []
    url = EXPLORER_API
    for page in range(1, max_pages + 1):
        req = urllib.request.Request(url, headers={"User-Agent": "reth-genesis-export/1.0"})
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.load(resp)
        items = data.get("items", [])
        print(f"explorer page {page}: {len(items)} accounts", file=sys.stderr)
        for item in items:
            addrs.append(item["hash"])
        npp = data.get("next_page_params")
        if not npp:
            break
        encoded = urllib.parse.quote(json.dumps(npp, separators=(",", ":")))
        url = f"{EXPLORER_API}?next_page_params={encoded}"
    return addrs


def fetch_all_accounts_at_block(block: str) -> dict[str, dict]:
    """Paginate debug_accountRange; returns address -> account info."""
    accounts: dict[str, dict] = {}
    start = "0x" + "0" * 64
    page = 0
    while True:
        page += 1
        res = rpc(
            "debug_accountRange",
            [block, start, 1000, False, False, False],
        )
        batch = res.get("accounts", {})
        accounts.update(batch)
        print(f"rpc account page {page}: {len(batch)} accounts (total {len(accounts)})", file=sys.stderr)
        nxt = res.get("next")
        if not nxt:
            break
        start = nxt if str(nxt).startswith("0x") else "0x" + str(nxt)
    return accounts


def normalize_storage(raw: dict | None) -> dict[str, str]:
    if not raw:
        return {}
    out: dict[str, str] = {}
    for slot, value in raw.items():
        slot_hex = slot.lower().removeprefix("0x").zfill(64)
        val = value if isinstance(value, str) else str(value)
        val_hex = val.removeprefix("0x").zfill(64)
        if val_hex == "0" * 64:
            continue
        out[f"0x{slot_hex}"] = f"0x{val_hex}"
    return out


def account_to_alloc_entry(info: dict) -> dict | None:
    balance = info.get("balance", "0")
    if isinstance(balance, int):
        balance = hex(balance)
    elif isinstance(balance, str) and not balance.startswith("0x"):
        balance = hex(int(balance))

    nonce = info.get("nonce", 0)
    if isinstance(nonce, str):
        nonce = int(nonce, 16) if nonce.startswith("0x") else int(nonce)

    code = info.get("code") or "0x"
    if code in ("0x", ""):
        code = None

    storage = normalize_storage(info.get("storage"))

    # Skip empty EOAs
    bal_int = int(balance, 16) if balance not in ("0", "0x0") else 0
    if bal_int == 0 and not code and not storage and nonce == 0:
        return None

    entry: dict = {"balance": balance if balance.startswith("0x") else (hex(bal_int) if bal_int else "0x0")}
    if bal_int == 0:
        entry["balance"] = "0x0"
    if nonce != 0:
        entry["nonce"] = hex(nonce) if nonce else "0x0"
    if code:
        entry["code"] = code
    if storage:
        entry["storage"] = storage
    return entry or {"balance": "0x0"}


def build_genesis(alloc: dict) -> dict:
    return {
        "config": {
            "chainId": CHAIN_ID,
            "homesteadBlock": 0,
            "daoForkSupport": True,
            "eip150Block": 0,
            "eip155Block": 0,
            "eip158Block": 0,
            "byzantiumBlock": 0,
            "constantinopleBlock": 0,
            "petersburgBlock": 0,
            "istanbulBlock": 0,
            "muirGlacierBlock": 0,
            "berlinBlock": 0,
            "londonBlock": 0,
            "arrowGlacierBlock": 0,
            "grayGlacierBlock": 0,
            "shanghaiTime": 0,
            "cancunTime": 0,
            "pragueTime": 0,
            "terminalTotalDifficulty": 0,
            "terminalTotalDifficultyPassed": True,
        },
        "nonce": "0x0",
        "timestamp": "0x0",
        "extraData": "0x",
        "gasLimit": "0x1c9c380",
        "difficulty": "0x0",
        "mixHash": "0x0000000000000000000000000000000000000000000000000000000000000000",
        "coinbase": "0x0000000000000000000000000000000000000000",
        "alloc": alloc,
    }


def main() -> None:
    args = sys.argv[1:]
    explorer_only = False
    if args and args[0] == "--explorer-only":
        explorer_only = True
        args = args[1:]
    out_path = Path(args[0] if args else "genesis-magicalhash-testnet.json")

    print("Fetching explorer account list (for logging / optional filter)...", file=sys.stderr)
    explorer_addrs: list[str] = []
    try:
        explorer_addrs = fetch_explorer_addresses()
        print(f"Explorer accounts fetched: {len(explorer_addrs)}", file=sys.stderr)
    except Exception as exc:
        print(f"Explorer API failed ({exc})", file=sys.stderr)
        if explorer_only:
            raise SystemExit(
                "Cannot use --explorer-only when explorer pagination fails"
            ) from exc

    block = rpc("eth_blockNumber", [])
    print(f"Head block: {block}", file=sys.stderr)

    print("Fetching full state via debug_accountRange...", file=sys.stderr)
    all_accounts = fetch_all_accounts_at_block(block)
    print(f"On-chain accounts: {len(all_accounts)}", file=sys.stderr)

    if explorer_only:
        if not explorer_addrs:
            raise SystemExit("--explorer-only requires a complete explorer fetch")
        target_addrs = explorer_addrs
        print(f"Exporting {len(target_addrs)} explorer-listed accounts only", file=sys.stderr)
    else:
        # Default: export every account present on-chain at the head block.
        target_addrs = list(all_accounts.keys())
        print(f"Exporting all {len(target_addrs)} on-chain accounts", file=sys.stderr)
        if explorer_addrs:
            explorer_set = {a.lower() for a in explorer_addrs}
            onchain_set = {a.lower() for a in all_accounts}
            only_onchain = len(onchain_set - explorer_set)
            only_explorer = len(explorer_set - onchain_set)
            if only_onchain or only_explorer:
                print(
                    f"Note: {only_onchain} on-chain-only, {only_explorer} explorer-only",
                    file=sys.stderr,
                )

    alloc: dict[str, dict] = {}
    missing: list[str] = []

    for addr in target_addrs:
        key = addr
        info = all_accounts.get(addr) or all_accounts.get(addr.lower())
        if info is None:
            # case-insensitive lookup
            for k, v in all_accounts.items():
                if k.lower() == addr.lower():
                    info = v
                    key = k
                    break
        if info is None:
            missing.append(addr)
            # fallback: basic RPC
            bal = rpc("eth_getBalance", [addr, block])
            nonce = int(rpc("eth_getTransactionCount", [addr, block]), 16)
            code = rpc("eth_getCode", [addr, block])
            info = {"balance": bal, "nonce": nonce, "code": code, "storage": {}}
            if code and code != "0x":
                storage: dict[str, str] = {}
                for i in range(4096):
                    slot = hex(i)
                    val = rpc("eth_getStorageAt", [addr, slot, block])
                    if val != ZERO_STORAGE:
                        storage[slot] = val
                info["storage"] = storage
            key = addr

        entry = account_to_alloc_entry(info)
        if entry:
            alloc[key] = entry

    if missing:
        print(f"Warning: {len(missing)} explorer accounts not in accountRange; used RPC fallback", file=sys.stderr)

    genesis = build_genesis(alloc)
    out_path.write_text(json.dumps(genesis, indent=2) + "\n")
    contracts = sum(1 for v in alloc.values() if "code" in v)
    with_storage = sum(1 for v in alloc.values() if v.get("storage"))
    print(
        f"Wrote {out_path} — {len(alloc)} alloc entries ({contracts} contracts, {with_storage} with storage)",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()

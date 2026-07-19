#!/usr/bin/env python3
"""Export Magical Hash testnet state to a Reth-compatible genesis.json.

Supports L1 and L2. Prefers `debug_accountRange` when available; falls back to
explorer address enumeration + `eth_*` / `debug_storageRangeAt` (with keccak
preimage recovery for pathdb nodes that omit storage keys).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

# Avoid broken local HTTP proxies when calling the public explorer API.
os.environ.setdefault("NO_PROXY", "*")
os.environ.setdefault("no_proxy", "*")

ZERO_STORAGE = "0x" + "0" * 64

PRESETS = {
    "l2": {
        "rpc": "https://l2-rpc.testnet.magicalhash.com",
        "explorer_api": "https://l2-explorer.testnet.magicalhash.com/node-api/proxy/api/v2/addresses",
        "chain_id": 20250827,
        "default_out": "mhash/genesis-testnet-l2.json",
    },
    "l1": {
        "rpc": "https://rpc.testnet.magicalhash.com",
        "explorer_api": "https://explorer.testnet.magicalhash.com/node-api/proxy/api/v2/addresses",
        "chain_id": 20250810,
        "default_out": "mhash/genesis-testnet-l1.json",
    },
}


def _keccak(data: bytes) -> bytes:
    try:
        from Crypto.Hash import keccak as _k

        h = _k.new(digest_bits=256)
        h.update(data)
        return h.digest()
    except ImportError as exc:
        raise SystemExit(
            "pycryptodome is required for storage preimage recovery "
            "(pip install pycryptodome)"
        ) from exc


def keccak_hex(data: bytes) -> str:
    return "0x" + _keccak(data).hex()


def rpc(url: str, method: str, params: list) -> object:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        out = json.load(resp)
    if "error" in out:
        raise RuntimeError(f"{method}: {out['error']}")
    return out["result"]


def fetch_explorer_addresses(explorer_api: str, max_pages: int = 50) -> list[str]:
    """Fetch ranked accounts from the Blockscout proxy API."""
    addrs: list[str] = []
    url = explorer_api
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
        url = f"{explorer_api}?next_page_params={encoded}"
    return addrs


def fetch_all_accounts_at_block(rpc_url: str, block: str) -> dict[str, dict]:
    """Paginate debug_accountRange; returns address -> account info."""
    accounts: dict[str, dict] = {}
    start = "0x" + "0" * 64
    page = 0
    while True:
        page += 1
        res = rpc(
            rpc_url,
            "debug_accountRange",
            [block, start, 1000, False, False, False],
        )
        batch = res.get("accounts", {}) or {}
        accounts.update(batch)
        print(
            f"rpc account page {page}: {len(batch)} accounts (total {len(accounts)})",
            file=sys.stderr,
        )
        nxt = res.get("next")
        if not nxt or not batch:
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

    bal_int = int(balance, 16) if balance not in ("0", "0x0") else 0
    if bal_int == 0 and not code and not storage and nonce == 0:
        return None

    entry: dict = {
        "balance": balance if balance.startswith("0x") else (hex(bal_int) if bal_int else "0x0")
    }
    if bal_int == 0:
        entry["balance"] = "0x0"
    if nonce != 0:
        entry["nonce"] = hex(nonce)
    if code:
        entry["code"] = code
    if storage:
        entry["storage"] = storage
    return entry


def build_genesis(chain_id: int, alloc: dict) -> dict:
    return {
        "config": {
            "chainId": chain_id,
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


def build_storage_preimage_rainbow(
    addresses: list[str],
    max_slot: int,
    max_map_slot: int,
    max_uint_key: int,
    max_array_len: int = 512,
) -> dict[str, str]:
    """Map ``keccak(logical_slot)`` -> logical storage slot hex.

    Covers sequential slots, Solidity dynamic-array elements
    (``keccak(base) + index``), and common ``mapping`` layouts.
    """
    rainbow: dict[str, str] = {}

    def add_logical(logical_hex: str) -> None:
        raw = bytes.fromhex(logical_hex.removeprefix("0x").zfill(64))
        rainbow[keccak_hex(raw)] = "0x" + raw.hex()

    for i in range(max_slot + 1):
        add_logical("0x" + format(i, "064x"))

    # Dynamic array / bytes data region: elements live at keccak(slot)+i
    for slot in range(max_map_slot + 1):
        base = int.from_bytes(_keccak(slot.to_bytes(32, "big")), "big")
        for i in range(max_array_len):
            add_logical("0x" + format((base + i) % (1 << 256), "064x"))

    for slot in range(max_map_slot + 1):
        slot_b = slot.to_bytes(32, "big")
        for addr in addresses:
            a = addr.lower().removeprefix("0x").zfill(40)
            packed = bytes.fromhex(("00" * 12) + a) + slot_b
            add_logical(keccak_hex(packed))
        for n in range(max_uint_key + 1):
            packed = n.to_bytes(32, "big") + slot_b
            add_logical(keccak_hex(packed))

    return rainbow


def fetch_storage_via_range(
    rpc_url: str,
    block: str,
    addr: str,
    preimage_rainbow: dict[str, str],
) -> dict[str, str]:
    """Paginate debug_storageRangeAt and recover logical keys."""
    storage: dict[str, str] = {}
    start = "0x00"
    unmatched = 0
    while True:
        res = rpc(
            rpc_url,
            "debug_storageRangeAt",
            [block, 0, addr, start, 1000],
        )
        batch = res.get("storage") or {}
        for hashed, entry in batch.items():
            val = entry.get("value", ZERO_STORAGE)
            if val == ZERO_STORAGE:
                continue
            key = entry.get("key")
            if key:
                logical = key if key.startswith("0x") else "0x" + key
            else:
                hl = hashed.lower() if hashed.startswith("0x") else "0x" + hashed.lower()
                if not hl.startswith("0x"):
                    hl = "0x" + hl
                logical = preimage_rainbow.get(hl)
                if logical is None:
                    unmatched += 1
                    print(
                        f"  warning: no preimage for storage hash {hl} at {addr}",
                        file=sys.stderr,
                    )
                    continue
            storage[logical.lower()] = val if val.startswith("0x") else "0x" + val
        nxt = res.get("nextKey")
        if not nxt:
            break
        start = nxt if str(nxt).startswith("0x") else "0x" + str(nxt)
    if unmatched:
        print(f"  {addr}: {unmatched} storage slots skipped (no preimage)", file=sys.stderr)
    return storage


def fetch_account_via_rpc(
    rpc_url: str,
    addr: str,
    block: str,
    preimage_rainbow: dict[str, str],
) -> dict:
    bal = rpc(rpc_url, "eth_getBalance", [addr, block])
    nonce = int(rpc(rpc_url, "eth_getTransactionCount", [addr, block]), 16)
    code = rpc(rpc_url, "eth_getCode", [addr, block])
    info: dict = {"balance": bal, "nonce": nonce, "code": code, "storage": {}}
    if code and code != "0x":
        try:
            info["storage"] = fetch_storage_via_range(
                rpc_url, block, addr, preimage_rainbow
            )
        except Exception as exc:
            print(f"  storageRangeAt failed for {addr} ({exc}); scanning low slots", file=sys.stderr)
            storage: dict[str, str] = {}
            for i in range(4096):
                slot = hex(i)
                val = rpc(rpc_url, "eth_getStorageAt", [addr, slot, block])
                if val != ZERO_STORAGE:
                    storage[slot] = val
            info["storage"] = storage
    return info


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--preset",
        choices=sorted(PRESETS),
        default="l1",
        help="Network preset (default: l1)",
    )
    parser.add_argument("--rpc", help="Override JSON-RPC URL")
    parser.add_argument("--explorer-api", help="Override Blockscout addresses API URL")
    parser.add_argument("--chain-id", type=int, help="Override chain id written into genesis")
    parser.add_argument(
        "--explorer-only",
        action="store_true",
        help="Only export explorer-listed addresses (skip full accountRange dump)",
    )
    parser.add_argument(
        "--max-slot",
        type=int,
        default=2048,
        help="Max sequential storage slot for keccak preimage rainbow",
    )
    parser.add_argument(
        "--max-map-slot",
        type=int,
        default=64,
        help="Max mapping base slot for keccak preimage rainbow",
    )
    parser.add_argument("output", nargs="?", help="Output genesis.json path")
    args = parser.parse_args()

    preset = PRESETS[args.preset]
    rpc_url = args.rpc or preset["rpc"]
    explorer_api = args.explorer_api or preset["explorer_api"]
    chain_id = args.chain_id or preset["chain_id"]
    out_path = Path(args.output or preset["default_out"])

    print(f"Preset={args.preset} rpc={rpc_url} chainId={chain_id}", file=sys.stderr)

    print("Fetching explorer account list...", file=sys.stderr)
    explorer_addrs: list[str] = []
    try:
        explorer_addrs = fetch_explorer_addresses(explorer_api)
        print(f"Explorer accounts fetched: {len(explorer_addrs)}", file=sys.stderr)
    except Exception as exc:
        print(f"Explorer API failed ({exc})", file=sys.stderr)
        if args.explorer_only:
            raise SystemExit("Cannot use --explorer-only when explorer pagination fails") from exc

    block = rpc(rpc_url, "eth_blockNumber", [])
    print(f"Head block: {block} ({int(block, 16)})", file=sys.stderr)

    all_accounts: dict[str, dict] = {}
    if not args.explorer_only:
        print("Fetching full state via debug_accountRange...", file=sys.stderr)
        try:
            all_accounts = fetch_all_accounts_at_block(rpc_url, block)
            print(f"On-chain accounts: {len(all_accounts)}", file=sys.stderr)
        except Exception as exc:
            print(f"debug_accountRange failed ({exc})", file=sys.stderr)

    if not all_accounts:
        if not explorer_addrs:
            raise SystemExit("No accounts from debug_accountRange or explorer")
        print(
            "Falling back to explorer addresses + eth_*/debug_storageRangeAt",
            file=sys.stderr,
        )
        print("Building keccak preimage rainbow...", file=sys.stderr)
        # Include common system / coinbase addresses as mapping keys.
        try:
            head = rpc(rpc_url, "eth_getBlockByNumber", [block, False])
            miner = head.get("miner")
            if miner:
                explorer_addrs = list(dict.fromkeys([*explorer_addrs, miner]))
        except Exception:
            pass
        preimage_rainbow = build_storage_preimage_rainbow(
            explorer_addrs,
            max_slot=args.max_slot,
            max_map_slot=args.max_map_slot,
            max_uint_key=1024,
        )
        print(f"Rainbow size: {len(preimage_rainbow)}", file=sys.stderr)
        for i, addr in enumerate(explorer_addrs, 1):
            print(f"[{i}/{len(explorer_addrs)}] {addr}", file=sys.stderr)
            all_accounts[addr] = fetch_account_via_rpc(
                rpc_url, addr, block, preimage_rainbow
            )

    if args.explorer_only:
        if not explorer_addrs:
            raise SystemExit("--explorer-only requires a complete explorer fetch")
        target_addrs = explorer_addrs
        print(f"Exporting {len(target_addrs)} explorer-listed accounts only", file=sys.stderr)
    else:
        target_addrs = list(all_accounts.keys())
        print(f"Exporting all {len(target_addrs)} collected accounts", file=sys.stderr)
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

    # Ensure any explorer-only addresses missing from accountRange are filled via RPC.
    if explorer_addrs and not args.explorer_only:
        missing_explorer = [
            a for a in explorer_addrs if a.lower() not in {k.lower() for k in all_accounts}
        ]
        if missing_explorer:
            print(
                f"Fetching {len(missing_explorer)} explorer-only accounts via RPC...",
                file=sys.stderr,
            )
            preimage_rainbow = build_storage_preimage_rainbow(
                explorer_addrs,
                max_slot=args.max_slot,
                max_map_slot=args.max_map_slot,
                max_uint_key=1024,
            )
            for addr in missing_explorer:
                all_accounts[addr] = fetch_account_via_rpc(
                    rpc_url, addr, block, preimage_rainbow
                )
                target_addrs.append(addr)

    alloc: dict[str, dict] = {}
    lower_index = {k.lower(): (k, v) for k, v in all_accounts.items()}

    for addr in target_addrs:
        hit = lower_index.get(addr.lower())
        if hit is None:
            continue
        key, info = hit
        # accountRange may omit code/storage details — refresh contracts via RPC if needed
        if info.get("code") in (None, "", "0x") and "balance" in info and "storage" not in info:
            pass
        if "code" not in info or info.get("code") is True:
            # Some accountRange responses use booleans for code presence
            code = rpc(rpc_url, "eth_getCode", [key, block])
            info = dict(info)
            info["code"] = code
        entry = account_to_alloc_entry(info)
        if entry:
            # Checksum-style: keep original casing from source when possible
            alloc[key if key.startswith("0x") else "0x" + key] = entry

    # Normalize alloc keys to EIP-55-ish lowercase hex with 0x prefix (match prior L2 dump style:
    # mixed checksum from explorer). Keep as returned.
    genesis = build_genesis(chain_id, alloc)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(genesis, indent=2) + "\n")
    contracts = sum(1 for v in alloc.values() if "code" in v)
    with_storage = sum(1 for v in alloc.values() if v.get("storage"))
    print(
        f"Wrote {out_path} — {len(alloc)} alloc entries "
        f"({contracts} contracts, {with_storage} with storage)",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()

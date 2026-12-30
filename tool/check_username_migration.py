#!/usr/bin/env python3
"""Compare independent finalized ownership evidence with an Uplink relay checkpoint, offline."""

import argparse
import json
from pathlib import Path
import re
import sys


DIRECTORY = "0xc7d1a734ebe3dfffa1327dcfaa1df4558a13d8ea"
COLLECTION = "0x914c2cc6966be297b95217a4eac0799e6896afbf"
TREASURY = "0xbeb2836305ef8a5d8968200e344c8cc709252a45"
ISSUER = "0xd137a62792c41f2b3eee86d766e38a4944f20d52"
USDC = "0x754704bc059f8c67012fed69bc8a327a5aafb603"
ZERO = "0x" + "0" * 40
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
# ABI-encoded (bytes(""), bytes16(0), uint64(0)) returned by holderOf for an unclaimed key.
EMPTY_HOLDER = "0x" + f"{96:064x}" + "0" * 192
PINS = {
    "chainId": 143, "collection": COLLECTION, "directory": DIRECTORY, "registrar": COLLECTION,
    "active": True, "pendingRegistrar": ZERO, "signer": ISSUER, "pendingSigner": ZERO,
    "treasury": TREASURY, "usdc": USDC, "mintPriceWei": "1000000000000000000", "saleFeeBps": 300,
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs), "duplicate JSON field")
    return fields


def read(path):
    # Never include submitted contents, names, addresses or secrets in diagnostics.
    try:
        with path.open(encoding="utf-8") as src:
            return json.load(src, object_pairs_hook=unique, parse_float=reject_number, parse_constant=reject_number)
    except (OSError, UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("unreadable snapshot") from exc


def reject_number(_):
    raise ValueError("expected integer JSON quantities")


def hexdata(value, length):
    require(isinstance(value, str) and re.fullmatch(f"0x[0-9a-f]{{{length}}}", value), "invalid hex data")
    return value[2:]


def word(value):
    return int(hexdata(value, 64), 16)


def account(encoded):
    require(encoded.startswith("0" * 24), "noncanonical address word")
    return "0x" + encoded[24:]


def quantity(value):
    require(isinstance(value, str) and re.fullmatch("0x(0|[1-9a-f][0-9a-f]*)", value), "invalid RPC quantity")
    return int(value, 16)


def check_header(state, relay, block_hash, first_block, count):
    require(isinstance(state, dict) and isinstance(relay, dict), "expected two JSON objects")
    for name, expected in PINS.items():
        require(type(state.get(name)) is type(expected) and state[name] == expected, "check pin " + name)
    require(word(block_hash) and state["hash"] == block_hash, "wrong finalized hash")
    require(type(first_block) is int and type(count) is int and count >= 0, "invalid anchor quantities")
    for field in ("height", "from", "timestamp", "priorityStartsAt", "priorityEndsAt"):
        require(type(state[field]) is int and state[field] > 0, "invalid " + field)
    require(state["from"] == first_block <= state["height"], "unexpected deployment range")
    start = state["priorityStartsAt"]
    require(start <= state["timestamp"] and state["priorityEndsAt"] == start + 90 * 86400, "invalid priority window")
    for field in ("height", "hash", "from", "collection", "directory"):
        require(type(relay[field]) is type(state[field]) and relay[field] == state[field], "wrong relay " + field)
    tokens = state["tokens"]
    require(isinstance(tokens, dict) and len(tokens) == count, "unexpected mint count")
    for field in ("issued", "keys"):
        keys = relay[field]
        require(isinstance(keys, list) and all(isinstance(k, str) for k in keys)
                and len(keys) == len(set(keys)), "invalid relay " + field)
    require(set(relay["issued"]) == set(tokens), "relay exclusion set differs")
    require(set(relay["keys"]) <= set(tokens), "unknown relay candidate")


def replay(logs, state, companion):
    """Logs must be a complete, canonical, ordered ERC-721 Transfer history."""
    require(isinstance(logs, list), "expected Transfer array")
    if companion is not None:
        hexdata(companion, 40)
        require(companion not in (ZERO, DIRECTORY, COLLECTION, ISSUER, TREASURY, USDC), "invalid companion")
    owners, epochs, deliveries = {}, {}, {}
    last = (0, -1)
    last_hash = None
    for row in logs:
        require(row["address"] == COLLECTION and row["removed"] is False and row["data"] == "0x",
                "unrecognized or removed log")
        height, index = quantity(row["blockNumber"]), quantity(row["logIndex"])
        require(state["from"] <= height <= state["height"] and (height, index) > last,
                "duplicate, unordered or out-of-range log")
        block, tx = row["blockHash"], row["transactionHash"]
        require(word(block) and word(tx), "missing log anchor")
        require(height != last[0] or block == last_hash, "conflicting block hashes")
        require(height != state["height"] or block == state["hash"], "wrong final log hash")
        last, last_hash = (height, index), block
        topics = row["topics"]
        require(isinstance(topics, list) and len(topics) == 4 and topics[0] == TRANSFER, "unexpected event")
        src, dst = (account(hexdata(t, 64)) for t in topics[1:3])
        key = hexdata(topics[3], 64)
        require(int(key, 16) != 0 and dst not in (ZERO, COLLECTION), "invalid name or destination")
        require(owners.get(key, ZERO) == src, "duplicate mint or discontinuous owner history")
        if dst == companion:
            require(src == ZERO, "unexpected transfer into companion")
            deliveries[key] = (block, tx)
        if src == companion:
            require(deliveries.pop(key, None) == (block, tx), "companion delivery crossed transactions")
        owners[key] = dst
        epochs[key] = epochs.get(key, 0) + 1
    require(not deliveries, "undelivered companion mint")
    require(owners.keys() == state["tokens"].keys(), "Transfer and lookup inventories differ")
    return owners, epochs


def reconcile(state, logs, relay, *, block_hash, first_block, count, companion=None):
    check_header(state, relay, block_hash, first_block, count)
    owners, epochs = replay(logs, state, companion)
    candidates = set(relay["keys"])
    bound, listed = 0, 0
    for key, row in state["tokens"].items():
        require(row["holderOf"] == EMPTY_HOLDER, "free directory record conflicts with a minted key")
        data = hexdata(row["lookup"], 512)
        owner, identity, epoch, revision, buyer, currency, price, deadline = [
            data[i:i + 64] for i in range(0, 512, 64)
        ]
        require(account(owner) == account(hexdata(row["ownerOf"], 64)) == owners[key], "wallet owner differs")
        require(int(epoch, 16) == epochs[key] <= int(revision, 16), "epoch or listing revision differs")
        require(word(row["mintNonce"]) > 0 and word(row["bindingNonce"]) >= epochs[key] - 1, "invalid nonce")
        require(identity.endswith("0" * 32), "noncanonical binding")
        if int(identity, 16):
            require(key in candidates and word(row["bindingNonce"]) >= epochs[key], "missing binding evidence")
            bound += 1
        if int(price, 16):
            require(account(buyer) not in (COLLECTION, owners[key]) and account(currency) in (ZERO, USDC)
                    and int(price, 16) >= 34 and state["timestamp"] < int(deadline, 16) < 2**64
                    and int(revision, 16) > epochs[key], "invalid live listing")
            listed += 1
        else:
            require(int(buyer + currency + deadline, 16) == 0, "incomplete listing")
    return f"{count} issued, {bound} bound, {listed} listed at block {state['height']}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="pinned mainnet eth_call results")
    parser.add_argument("transfers", type=Path, help="independent collection Transfer logs")
    parser.add_argument("checkpoint", type=Path, help="relay premium-keys.json")
    parser.add_argument("--block-hash", required=True)
    parser.add_argument("--first-block", type=int, required=True)
    parser.add_argument("--mint-count", type=int, required=True, help="independent count of collection Minted events")
    parser.add_argument("--companion", help="reviewed helper address for same-transaction delivery checks")
    parser.add_argument("--restored", type=Path, help="second independently derived same-block snapshot")
    args = parser.parse_args(argv)
    try:
        state = read(args.snapshot)
        summary = reconcile(state, read(args.transfers), read(args.checkpoint), block_hash=args.block_hash,
                            first_block=args.first_block, count=args.mint_count, companion=args.companion)
        if args.restored:
            # Python compares True and 1 as equal. Preserve value types in the comparison.
            require(json.dumps(state, sort_keys=True) == json.dumps(read(args.restored), sort_keys=True),
                    "restored inventory differs from the original")
    except ValueError as exc:
        print("STOP", exc, file=sys.stderr)
        return 1
    except (TypeError, KeyError, IndexError, RecursionError):
        print("STOP malformed snapshot", file=sys.stderr)
        return 1
    print("Reconciled", summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Read-only Monad gas probe. Only disposable synthetic checkout data leaves this process."""

import hashlib
import sys
import time

from check_username_migration import COLLECTION, DIRECTORY as NAMES, ISSUER
from local_collectibles import Local
from mainnet_batch import NAME as BATCH, build as batch_build, verify_immutables
from mainnet_collectibles import (CHAIN, DIRECTORY, MARKET, ZERO, Rpc, artifacts as collection_build,
                                  cast, check_runtime, data_hash, decimal, require, word)

HOSTS = ("https://rpc.monad.xyz", "https://rpc2.monad.xyz")
RUNTIME = {
    MARKET: "e24bc245cb56c2a779e6b0b3c7505a9ed48cd0de783337994bac327b2ba1fa6e",
    DIRECTORY: "d804d5556b03b658ebdd53b4df16da5a1ac19bcf9a371575246dc9a1090d5512",
}
# These are simulation addresses only. Never configure a client with the resulting CREATE address.
SENDER = "0x" + "20" * 20
HELPER = "0xe0d8be8101f36ebe6b01abacec884422c39a1f62"
HOLDER = "0x" + "83" * 16
REGISTER = "register((bytes32,bytes16,address,uint64,bytes,bytes)[])"
PRICE = 10**18
SIZES = (1, 2, 3, 50)


class ReadOnly(Rpc):
    def __call__(self, method, *args):
        require(method in {"eth_chainId", "eth_getBlockByNumber", "eth_gasPrice", "eth_getCode",
                           "eth_getTransactionCount", "eth_call", "eth_estimateGas"}, "Read-only RPC")
        if method in {"eth_call", "eth_estimateGas"} and args[0].get("to") == HELPER:
            require(len(args) == 3 and HELPER in args[2] and COLLECTION in args[2],
                    "Helper calls require state overrides")
        return super().__call__(method, *args)


def anchor(nodes):
    require(len(nodes) == 2, "Need two nodes")
    require(all(decimal(r("eth_chainId")) == CHAIN for r in nodes), "Wrong chain")
    height = min(decimal(r("eth_getBlockByNumber", "finalized", False)["number"]) for r in nodes)
    heads = [r("eth_getBlockByNumber", hex(height), False) for r in nodes]
    require(len({(h["number"], h["hash"], h["timestamp"]) for h in heads}) == 1
            and decimal(heads[0]["number"]) == height, "Finalized blocks disagree")
    timestamp = decimal(heads[0]["timestamp"])
    require(-5 <= time.time() - timestamp < 120, "Stale block")
    return hex(height), heads[0]["hash"], timestamp


def deployment(rpc, at, artifacts):
    for name, target in ((MARKET, COLLECTION), (DIRECTORY, NAMES)):
        code = rpc("eth_getCode", target, at)
        check_runtime(artifacts[name], code)
        require(data_hash(code) == RUNTIME[name], "Unexpected deployed immutables")
    require(decimal(rpc("eth_getTransactionCount", SENDER, at)) == 0
            and rpc("eth_getCode", HELPER, at) == "0x", "Simulation addresses in use")
    signer = rpc("eth_call", {"to": COLLECTION, "data": "0x238ac933"}, at)
    require(signer == "0x" + word(ISSUER), "Real issuer changed")
    init = {"from": SENDER, "data": artifacts[BATCH]["bytecode"]["object"] + word(COLLECTION), "value": "0x0"}
    estimate = decimal(rpc("eth_estimateGas", init, at))
    runtime = rpc("eth_call", {**init, "gas": hex(estimate)}, at)
    verify_immutables(artifacts[BATCH], runtime, HELPER)
    return estimate, runtime


def typed(domain, target, kind, fields):
    return {
        "domain": {"name": domain, "version": "1", "chainId": CHAIN, "verifyingContract": target},
        "types": {
            "EIP712Domain": [{"name": k, "type": t} for k, t in
                             (("name", "string"), ("version", "string"), ("chainId", "uint256"),
                              ("verifyingContract", "address"))],
            kind: [{"name": k, "type": t} for k, t, _ in fields],
        },
        "primaryType": kind, "message": {k: v for k, _, v in fields},
    }


def synthetic_rows(deadline):
    # Reuse only this loopback node's random accounts and typed-data signer. No chain writes,
    # key export, testnet RPC, minting service or production account. Hash the chain 143 domain
    # explicitly since Local's own chain ID is deliberately different.
    node = Local()
    try:
        node.ready()
        payer, issuer = (a.lower() for a in node.rpc("eth_accounts")[:2])
        require(len({payer, issuer, ISSUER, HELPER, ZERO, COLLECTION}) == 6, "Unexpected mock roles")

        def digest(raw):
            return node.rpc("web3_sha3", "0x" + raw)[2:]

        def text_hash(s):
            return digest(s.encode().hex())

        def sign(data):
            signature = node.rpc("eth_signTypedData_v4", issuer, data)
            require(len(signature) == 132, "Wrong signature width")
            return signature

        domain = digest(text_hash("EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)")
                        + text_hash("Uplink Collectibles") + text_hash("1") + word(CHAIN) + word(COLLECTION))
        kind = text_hash("HolderMint(bytes32 nameKey,bytes16 holder,address buyer,address currency,"
                         "uint256 price,uint256 nonce,uint64 deadline)")
        rows = []
        for i in range(max(SIZES)):
            key = hashlib.sha256(f"simulation-only:key:{i}".encode()).hexdigest()
            recipient = "0x" + hashlib.sha256(f"simulation-only:gift:{i}".encode()).hexdigest()[-40:]
            checkout = digest("1901" + domain + digest(kind + key + HOLDER[2:].ljust(64, "0")
                              + word(HELPER) + word(0) + word(PRICE) + word(0) + word(deadline)))
            voucher = sign(typed("Uplink Collectibles", COLLECTION, "HolderMint", [
                ("nameKey", "bytes32", "0x" + key), ("holder", "bytes16", HOLDER),
                ("buyer", "address", HELPER), ("currency", "address", ZERO), ("price", "uint256", str(PRICE)),
                ("nonce", "uint256", "0"), ("deadline", "uint64", deadline)]))
            delivery = sign(typed("Uplink Batch Registrar", HELPER, "Delivery", [
                ("checkout", "bytes32", "0x" + checkout), ("payer", "address", payer),
                ("recipient", "address", recipient)]))
            rows.append(("0x" + key, HOLDER, recipient, str(deadline), voucher, delivery))
        return payer, issuer, rows
    finally:
        node.stop()


def overrides(payer, issuer, runtime):
    require(len({payer.lower(), issuer.lower(), ISSUER, HELPER, ZERO, COLLECTION, NAMES}) == 7,
            "Invalid simulation roles")
    # UplinkCollectiblesMainnet.signer is slot 9. ReentrancyGuard in the mock deployment
    # starts at slot 2 with NOT_ENTERED = 1. Keep existing chain state for all other slots.
    return {
        COLLECTION: {"stateDiff": {"0x" + word(9): "0x" + word(issuer)}},
        HELPER: {"code": runtime, "stateDiff": {"0x" + word(2): "0x" + word(1)}},
        payer: {"balance": hex(100 * PRICE)},
    }


def check_overrides(rpc, at, state, issuer):
    for target, selector, expected in ((COLLECTION, "238ac933", issuer), (HELPER, "7de1e536", COLLECTION)):
        answer = rpc("eth_call", {"to": target, "data": "0x" + selector}, at, state)
        require(answer == "0x" + word(expected), "Missing state override or wrong target")


def request(payer, rows):
    data = cast("calldata", REGISTER, "[" + ",".join("(" + ",".join(row) + ")" for row in rows) + "]")
    require(data.startswith("0x60e9c5d4"), "Unexpected selector")
    return {"from": payer, "to": HELPER, "data": data, "value": hex(PRICE * len(rows))}


def wallet(count, estimates, prices):
    # Match username_chain.dart _fees for a batch. 50 is a stress case outside the app limit.
    limit = (max(estimates) * 110 + 99) // 100
    maximum = 300_000 + 580_000 * count
    price = (max(prices) * 11 + 9) // 10
    require(min(estimates) >= 100_000 + 465_000 * count and limit <= min(maximum, 30_000_000),
            f"Gas out of bounds for {count} rows: {estimates}, padded {limit}")
    require(min(prices) > 0 and 2_000_000_000 <= price <= 250_000_000_000, "Gas price outside wallet bounds")
    return limit, price


def execute(nodes, tx, at, state, limit, expected):
    for r in nodes:
        answer = r("eth_call", {**tx, "gas": hex(limit)}, at, state)
        require(answer == "0x" + word(expected), f"Expected {expected} delivered, got {answer}")


def main():
    require(len(sys.argv) == 1, "No arguments, keys or network configuration accepted")
    require(cast("compute-address", "--nonce", "0", SENDER).lower() == HELPER, "Wrong mock CREATE address")
    artifacts = {**collection_build(), BATCH: batch_build()}
    nodes = [ReadOnly(host) for host in HOSTS]
    at, block_hash, timestamp = anchor(nodes)
    prices = [decimal(r("eth_gasPrice")) for r in nodes]
    print(f"Monad {CHAIN}, block {decimal(at)} {block_hash}, timestamp {timestamp}, prices (wei) {prices}")
    contracts = [deployment(r, at, artifacts) for r in nodes]
    require(contracts[0][1] == contracts[1][1], "Constructor runtimes disagree")
    runtime = contracts[0][1]
    print(f"Both production code pins matched. Constructor gas {[c[0] for c in contracts]}")
    payer, issuer, rows = synthetic_rows(timestamp + 590)
    state = overrides(payer, issuer, runtime)
    for r in nodes:
        check_overrides(r, at, state, issuer)
    limits = {}
    for n in SIZES:
        tx = request(payer, rows[:n])
        estimates = [decimal(r("eth_estimateGas", tx, at, state)) for r in nodes]
        limit, price = wallet(n, estimates, prices)
        limits[n] = limit
        for r, estimate in zip(nodes, estimates):
            execute([r], tx, at, state, estimate, n)
        execute(nodes, tx, at, state, limit, n)
        print(f"{n} delivered, estimates {estimates}, padded limit {limit}, max gas fee (wei) {price * limit}")
    # Replay row 0 within one simulated checkout. The return value must reflect the skip.
    execute(nodes, request(payer, [rows[0], rows[0], rows[2]]), at, state, limits[3], 2)
    print("Duplicate control delivered 2/3 as expected. No broadcasts.")


if __name__ == "__main__":
    main()

"""Read-only replay of the public day roots and watcher registry. Never signs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import tempfile
from pathlib import Path

from mainnet_collectibles import ROOT, Rpc, address, cast, check_runtime, data_hash, decimal, require, word
from stardust_plan import PAYER, SAFE, TREASURY

SOURCE = "0xd6498684aca291db64af242a1a6f1a7da0588f70"
SOURCES = ("https://testnet-rpc.monad.xyz", "https://rpc.ankr.com/monad_testnet")
MAINNET = ("https://rpc.monad.xyz", "https://rpc2.monad.xyz")
NAME = "RelayProofsMainnet"
PIN = "0c0b1a95c951752b6ac68b7290a3e3f94b6457fc0e7d65e1f590d0dada8e695b"
HASH = "0x79e7105b8e2d56e6ef12dec7532abda60fba6e24074e6f3519998e98357b5722"
HEIGHT = 92499881
BLOCK_HASH = "0x33c49393a6546b3b690c0366783eca12bf211d109a01c2aadc798b07b8cff0a9"
FIRST = 20800
START = 20817
QUORUM = 5
HISTORY = "(bytes32,bytes32,uint32,uint32,uint64,uint64)[]"
MANIFEST = ROOT / "deployments/relay-proofs-import.json"


def roster():
    record = json.loads((ROOT / "deployments/monad-testnet.json").read_text())["relayProofs"]
    require(address(record["address"]) == SOURCE, "Unexpected proof source")
    watchers = list(map(address, record["watchers"]))
    require(len(watchers) == 20 and sorted(set(watchers)) == watchers, "Invalid roster")
    return watchers


def snapshot(rpc):
    require(decimal(rpc("eth_chainId")) == 10143, "Unexpected source network")
    block = rpc("eth_getBlockByNumber", hex(HEIGHT), False)
    require(decimal(rpc("eth_getBlockByNumber", "finalized", False)["number"]) >= HEIGHT
            and block["hash"] == BLOCK_HASH and decimal(block["timestamp"]) // 86400 == START,
            "Unfinalized or changed source block")
    watchers = roster()

    def read(method, argument="", size=1):
        data = rpc("eth_call", {"to": SOURCE, "data": method + argument}, hex(HEIGHT))
        require(data.startswith("0x") and len(data) == size * 64 + 2, "Invalid ABI word count")
        return [decimal(data[i:i + 64]) for i in range(2, len(data), 64)]

    last = cast("sig", "lastDay()")
    require(read(last) == [START - 1] and read(cast("sig", "quorum()")) == [QUORUM], "Unexpected epoch boundary")
    require(decimal(rpc("eth_call", {"to": SOURCE, "data": last}, "finalized")) == START - 1,
            "Source advanced. Stop and reconcile before changing the release pins.")
    watch = cast("sig", "watchers(address)")
    for account in watchers:
        require(read(watch, word(account), 2) == [FIRST, 0], "Changed watcher activation")
    days = []
    selector = cast("sig", "dayOf(uint32)")
    for n in range(FIRST, START):
        wr, pr, roots, rows, paid, posted = read(selector, word(n), 6)
        require(wr and pr and roots == 20 and rows > 0 and (n + 1) * 86400 <= posted <= decimal(block["timestamp"]),
                "Incomplete day record")
        days.append(["0x" + word(wr), "0x" + word(pr), roots, rows, paid, posted])
    require(rpc("eth_getBlockByNumber", hex(HEIGHT), False)["hash"] == BLOCK_HASH, "Source changed")
    return dict(chain=10143, contract=SOURCE, block=HEIGHT, blockHash=BLOCK_HASH,
                first=FIRST, firstMainnet=START, quorum=QUORUM, watchers=watchers, days=days)


def encode(manifest):
    watchers = "[" + ",".join(manifest["watchers"]) + "]"
    rows = "[" + ",".join("(" + ",".join(map(str, day)) + ")" for day in manifest["days"]) + "]"
    return cast("abi-encode", "f(address[]," + HISTORY + ")", watchers, rows)


def commitment(manifest):
    return cast("keccak", encode(manifest))


def both(operation, urls):
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda url: operation(Rpc(url)), urls)
    require(a == b, "Independent providers disagree")
    return a


def artifact():
    with tempfile.TemporaryDirectory() as directory:
        subprocess.run(["forge", "build", "--offline", "--quiet", "--no-cache", "--out", directory,
                        "src/" + NAME + ".sol"], cwd=ROOT, check=True)
        obj = json.loads((Path(directory) / (NAME + ".sol") / (NAME + ".json")).read_text())
        require(data_hash(obj["bytecode"]["object"]) == PIN, "Unexpected RelayProofs creation code")
        return obj


def init(obj, data):
    require(data_hash(obj["bytecode"]["object"]) == PIN and commitment(data) == HASH, "Unapproved import")
    return obj["bytecode"]["object"] + encode(data)[2:]


def verify_contract(read, obj, data):
    """Compare all roles, watcher intervals, roots and totals. read takes a selector with no 0x."""
    selectors = obj["methodIdentifiers"]
    for method, expected in {"owner()": SAFE, "keeper()": PAYER, "quorum()": QUORUM, "lastDay()": START - 1,
                             "FIRST_MAINNET_DAY()": START, "SOURCE()": SOURCE, "SOURCE_BLOCK()": HEIGHT,
                             "SOURCE_BLOCK_HASH()": BLOCK_HASH, "HISTORY_HASH()": HASH,
                             "pendingKeeper()": 0, "pendingOwner()": 0}.items():
        require(read(selectors[method]) == "0x" + word(expected), "Unexpected " + method)
    for watcher in data["watchers"]:
        require(read(selectors["watchers(address)"] + word(watcher)) == "0x" + word(FIRST) + word(0),
                "Unexpected watcher interval")
    for day, entry in enumerate(data["days"], FIRST):
        require(read(selectors["dayOf(uint32)"] + word(day)) == "0x" + "".join(map(word, entry)),
                "Unexpected imported proof")


def estimate(rpc, obj, code):
    require(decimal(rpc("eth_chainId")) == 143, "Wrong deployment chain")
    head = rpc("eth_getBlockByNumber", "finalized", False)
    require(decimal(head["timestamp"]) // 86400 == START, "UTC boundary changed")
    require(decimal(rpc("eth_call", {"to": SAFE, "data": "0xe75235b8"}, "finalized")) == 2, "Safe changed")
    token = json.loads((ROOT / "deployments/stardust-mainnet.json").read_text())["token"]["address"]
    for role, expected in [("owner()", SAFE), ("spender()", PAYER)]:
        require(rpc("eth_call", {"to": token, "data": cast("sig", role)}, "finalized") == "0x" + word(expected),
                "Stardust role changed")
    tx = {"from": TREASURY, "value": "0x0", "data": code}
    gas = decimal(rpc("eth_estimateGas", tx))
    require(0 < gas < 5500000, "Unexpected gas")
    check_runtime(obj, rpc("eth_call", {**tx, "gas": hex(gas * 115 // 100)}, "finalized"))
    return gas


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--estimate", action="store_true")
    args = parser.parse_args()
    data = both(snapshot, SOURCES)
    print("Verified", len(data["watchers"]), "watchers", len(data["days"]), "days",
          sum(row[4] for row in data["days"]), "SDUST paid. Commitment", commitment(data))
    if args.output:
        with args.output.open("x") as out:
            json.dump(data, out, indent=2)
            out.write("\n")
    else:
        require(json.loads(MANIFEST.read_text()) == data, "Snapshot mismatch")
    if args.estimate:
        obj = artifact()
        code = init(obj, data)
        print("Estimated gas", [estimate(Rpc(url), obj, code) for url in MAINNET])

#!/usr/bin/env python3
"""Verify a single paused Stardust sale on Monad mainnet. No inventory, role or Safe changes."""
import argparse
import fcntl
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

import mainnet_batch as batch
import mainnet_collectibles as base
import mainnet_stardust_registrar as prior
from mainnet_collectibles import data_hash, decimal, require, word
from mainnet_safe import keccak
from stardust_plan import TREASURY, SAFE

NAME = "StardustSale"
NONCE = 29
TARGET = "0x692b0ff75a7583e01c758421850aa4f7e9583d5b"
RUNTIME = "0x0f64201c247c3baecd7329ecf6c052ade3e738fe61bfd7d0eba63515c3dc2229"
CREATION = "594dcdf3f518081bc8de068e524bb1680fd550a7bc1bb1be9881a8e7c7aa5cea"
RATE = 2_000
LIMIT = 2_000_000 * 10**18
GAS = 2_480_000
ENDPOINTS = ("https://rpc.monad.xyz", "https://rpc3.monad.xyz")
LAUNCH = Path.home() / ".config/uplink/monad-usernames-143/username-launch.json"
PARAMS = dict(contract=NAME, address=TARGET, codeHash=RUNTIME, chain=143, nonce=NONCE,
              treasury=TREASURY, token=prior.TOKEN, usdc=base.USDC, rate=RATE,
              dailyLimitBaseUnits=str(LIMIT), owner=SAFE, inputSha256=CREATION)


class Rpc(base.Rpc):
    def __call__(self, method, *args):
        # A refused read may be retried. A submitted transaction never is.
        if method == "eth_sendRawTransaction":
            return super().__call__(method, *args)
        for delay in (1, 3, 5, None):
            try:
                return super().__call__(method, *args)
            except (OSError, RuntimeError) as exc:
                if delay is None or (isinstance(exc, RuntimeError) and "RPC failed on" not in str(exc)):
                    raise
                time.sleep(delay)


def creation(obj):
    return obj["bytecode"]["object"] + word(TREASURY) + word(RATE) + word(LIMIT)


def build():
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(["forge", "build", "--offline", "--no-cache", "--quiet", "--out", out,
                        "src/" + NAME + ".sol"], cwd=base.ROOT, env=base.ENV, check=True)
        obj = json.loads((Path(out) / (NAME + ".sol") / (NAME + ".json")).read_text())
    require(data_hash(creation(obj)) == CREATION, "Unexpected creation code or sale terms")
    return obj


def validate(step):
    require(all(step[k] == v for k, v in PARAMS.items()) and 21000 <= step["gas"] <= GAS
            and step["maxFeePerGas"] == prior.MAX_PRICE
            and 0 <= step["maxPriorityFeePerGas"] <= 2 * base.GWEI,
            "Unexpected sale, deployment terms or fee")


class Sale(prior.Registrar):
    def init(self, name):
        return creation(self.builds[name]) if name == NAME else super().init(name)

    def preflight(self):
        require(self.verify_safe() == 5, "Safe nonce changed. Review the intervening action first")
        self.pins()

    def quote(self):
        self.preflight()
        require(self.nonce() == NONCE and self.predict(NONCE) == TARGET
                and self.rpc("eth_getCode", TARGET, "latest") == "0x", "Wrong nonce or address in use")
        tx = {"from": TREASURY, "nonce": hex(NONCE), "value": "0x0", "data": self.init(NAME)}
        terms = self.terms(tx, GAS, 0)
        code = self.rpc("eth_call", dict(tx, gas=hex(terms["gas"])), self.at)
        base.check_runtime(self.builds[NAME], code)
        require(keccak(code) == RUNTIME, "Deployment simulation returned different code")
        step = {**PARAMS, **terms, "runtimeSha256": data_hash(code)}
        validate(step)
        return step

    def finalized(self, step):
        validate(step)
        txid = step["tx"]
        require(re.fullmatch("0x[0-9a-f]{64}", txid), "Wrong transaction hash")
        self.network()
        receipt = self.rpc("eth_getTransactionReceipt", txid)
        if not receipt or decimal(receipt["blockNumber"]) > self.height:
            return None
        block = self.rpc("eth_getBlockByNumber", receipt["blockNumber"], False)
        require(decimal(receipt["status"]) == 1 and receipt["transactionHash"].lower() == txid
                and receipt["from"].lower() == TREASURY and receipt["to"] is None
                and receipt["contractAddress"].lower() == TARGET and receipt["blockHash"] == block["hash"],
                "Missing or unexpected sale deployment")
        tx = self.rpc("eth_getTransactionByHash", txid)
        self.check_tx(step, tx)
        require(tx["hash"].lower() == txid and tx["blockHash"] == block["hash"], "Wrong sale transaction")
        self.pins()
        code = self.rpc("eth_getCode", TARGET, self.at)
        require(keccak(code) == RUNTIME and data_hash(code) == step["runtimeSha256"], "Wrong live sale code")
        fields = dict(token=prior.TOKEN, usdc=base.USDC, treasury=TREASURY, rate=RATE, dailyLimit=LIMIT,
                      PILOT_AMOUNT=50000 * 10**18, PILOT_TREASURY=TREASURY, PILOT_RATE=RATE)
        for field, expected in fields.items():
            method = self.builds[NAME]["methodIdentifiers"][field + "()"]
            require(self.read(TARGET, method) == "0x" + word(expected), "Wrong sale field " + field)
        logs = [log for log in receipt["logs"] if log["address"].lower() == TARGET and not log.get("removed")]
        paused = keccak("0x" + b"Paused(address)".hex())
        require(any(log["topics"] == [paused] and log["data"] == "0x" + word(TREASURY) for log in logs),
                "Missing initial pause event")
        gas, price = decimal(receipt["gasUsed"]), decimal(receipt["effectiveGasPrice"])
        require(0 < gas <= step["gas"] and 0 < price <= prior.MAX_PRICE, "Unexpected deployment charge")
        return {**step, "block": decimal(receipt["blockNumber"]), "blockHash": block["hash"],
                "gasUsed": gas, "paidWei": str(gas * price)}


def run(launch, interactive):
    path = launch.parent / "stardust-sale-create-143.json"
    require(not launch.is_symlink() and not path.is_symlink(), "Unexpected journal link")
    key = launch.parent / "deployer" if interactive else None
    if interactive:
        require(sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty() and key.is_file()
                and not key.is_symlink(), "Use Terminal and the encrypted deployer directly")
    builds = {**base.artifacts(), NAME: build()}
    nodes = [Sale(launch, path, key, builds, Rpc(url)) for url in ENDPOINTS]
    for n in nodes:
        n.args.signing_attempts = 3
    print("Paused sale only. 2,000 SDUST per USDC. Treasury", TREASURY, flush=True)
    batch.run(nodes, path, interactive and not path.exists())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--launch", type=Path, default=LAUNCH)
    parser.add_argument("--interactive", action="store_true", help="Request a local deployment signature in Terminal")
    args = parser.parse_args()
    try:
        with open(str(args.launch) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run(args.launch, args.interactive)
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit(f"Stopped ({type(exc).__name__}). Verify the journal without --interactive before proceeding.")

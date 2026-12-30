#!/usr/bin/env python3
"""Create a dormant reserve and paused companion sale on Monad mainnet. No inventory, role or Safe changes."""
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
import stardust_pilot as pilot
import mainnet_stardust_bridge65 as replacement
import mainnet_collectibles as base
import mainnet_stardust_registrar as prior
from mainnet_collectibles import data_hash, decimal, require, word
from mainnet_safe import keccak
from stardust_plan import TREASURY, SAFE

NAME = "StardustReserve"
NONCE = 39
TARGET = "0x083bb211762e7aa55f67126bda3853e16076dad2"
CHILD = "0xe85c7ff317ef84f08645d4160209b540d5649e7f"
RUNTIME = "0x445462d56340484b30a799d42feab2b22fb80b494b99f080f7c816401185ed31"
SALE_HASH = "0x5227160636d016d03850b33b92a4d76ddc8a59f04b81501221d1117a08c8da56"
CREATION = "334b7dadf2c78cba7ca3ad802043b9656ebbe35c55713e5d0ff1b5e1585fb7d1"
RATE = 2_000
LIMIT = 1_500_000 * 10**18
GAS = 4_700_000
ENDPOINTS = ("https://rpc.monad.xyz", "https://rpc3.monad.xyz")
LAUNCH = Path.home() / ".config/uplink/monad-usernames-143/username-launch.json"
PARAMS = dict(contract=NAME, bridge=replacement.TARGET, sale=CHILD, saleCodeHash=SALE_HASH, address=TARGET, codeHash=RUNTIME, chain=143, nonce=NONCE,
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
    return obj["bytecode"]["object"] + word(replacement.TARGET)


def build():
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(["forge", "build", "--offline", "--no-cache", "--quiet", "--out", out,
                        "src/" + NAME + ".sol"], cwd=base.ROOT, env=base.ENV, check=True)
        obj = json.loads((Path(out) / (NAME + ".sol") / (NAME + ".json")).read_text())
    require(data_hash(creation(obj)) == CREATION, "Unexpected creation code or sale terms")
    return obj


def verify_links(obj, code):
    # A provider may derive CREATE addresses from the sender's block nonce,
    # even if the simulated call explicitly supplies a different nonce.
    expected = {word(replacement.TARGET), word(CHILD)}
    found = set()
    for group in obj["deployedBytecode"]["immutableReferences"].values():
        values = set()
        for ref in group:
            start = ref["start"] * 2 + 2
            require(ref["length"] == 32, "Unexpected immutable size")
            values.add(code[start:start + 64])
        require(len(values) == 1, "Inconsistent address references")
        found.update(values)
    require(found == expected, "Verify the bridge and child sale addresses at the finalized deployer nonce")


def validate(step):
    require(all(step[k] == v for k, v in PARAMS.items()) and 21000 <= step["gas"] <= GAS
            and step["maxFeePerGas"] == prior.MAX_PRICE
            and 0 <= step["maxPriorityFeePerGas"] <= 2 * base.GWEI,
            "Unexpected sale, deployment terms or fee")


class Sale(prior.Registrar):
    def init(self, name):
        return creation(self.builds[name]) if name == NAME else super().init(name)

    def preflight(self):
        require(self.verify_safe() == 13, "Safe nonce changed. Review the intervening action first")
        self.pins()
        for field, expected in dict(owner=SAFE, token=prior.TOKEN, paused=0, maxPerClaim=pilot.AMOUNT,
                                    dailyMintCap=pilot.REWARDS, pendingDailyMintCap=0, pendingMaxPerClaim=0, pendingLimitsAt=0).items():
            require(self.read(pilot.BRIDGE, pilot.selector(field + "()")) == "0x" + word(expected),
                    "Outgoing bridge changed: " + field)
        require(keccak(self.rpc("eth_getCode", replacement.TARGET, self.at)) == replacement.RUNTIME,
                "Unexpected replacement bridge code")
        for field, expected in dict(owner=SAFE, token=prior.TOKEN, paused=0, maxPerClaim=replacement.MAX_CLAIM,
                                    dailyMintCap=replacement.LIMIT, hardDailyCap=replacement.LIMIT,
                                    signer=replacement.SIGNER, guardian=replacement.GUARDIAN,
                                    pendingOwner=0, pendingLimitsAt=0, pendingSigner=0).items():
            require(self.read(replacement.TARGET, pilot.selector(field + "()")) == "0x" + word(expected),
                    "Replacement bridge changed: " + field)
        require(self.read(prior.TOKEN, pilot.selector("minter()")) == "0x" + word(pilot.BRIDGE) and
                self.read(prior.TOKEN, pilot.selector("pendingMinter()")) == "0x" + word(replacement.TARGET),
                "Verify pending minter")
        require(base.address(base.cast("compute-address", TARGET, "--nonce", "1")) == CHILD and
                self.rpc("eth_getCode", CHILD, "latest") == "0x", "Unexpected sale address")

    def quote(self):
        self.preflight()
        require(self.nonce() == NONCE and self.predict(NONCE) == TARGET
                and self.rpc("eth_getCode", TARGET, "latest") == "0x", "Wrong nonce or address in use")
        require(decimal(self.rpc("eth_getTransactionCount", TREASURY, self.at)) == NONCE,
                "Wait for the deployer nonce to finalize")
        tx = {"from": TREASURY, "nonce": hex(NONCE), "value": "0x0", "data": self.init(NAME)}
        terms = self.terms(tx, GAS, 0)
        code = self.rpc("eth_call", dict(tx, gas=hex(terms["gas"])), self.at)
        base.check_runtime(self.builds[NAME], code)
        verify_links(self.builds[NAME], code)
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
        require(keccak(self.rpc("eth_getCode", CHILD, self.at)) == SALE_HASH, "Wrong companion runtime")
        for address, fields in [
            (TARGET, dict(token=prior.TOKEN, bridge=replacement.TARGET, sale=CHILD, LOW=replacement.MAX_CLAIM,
                          DELIVERY=LIMIT, OPENING=10_000_000 * pilot.UNIT, REWARDS=5_000_000 * pilot.UNIT,
                          PER_CLAIM=replacement.MAX_CLAIM, TREASURY=TREASURY)),
            (CHILD, dict(token=prior.TOKEN, usdc=base.USDC, treasury=TREASURY, dailyLimit=LIMIT)),
        ]:
            for field, expected in fields.items():
                require(self.read(address, pilot.selector(field + "()")) == "0x" + word(expected),
                        "Wrong reserve or sale field " + field)
        logs = [log for log in receipt["logs"] if log["address"].lower() == CHILD and not log.get("removed")]
        paused = keccak("0x" + b"Paused(address)".hex())
        configured = keccak("0x" + b"Configured(address,uint256,uint256)".hex())
        require(any(log["topics"] == [paused] and log["data"] == "0x" + word(TARGET) for log in logs),
                "Missing initial pause event")
        require(any(log["topics"] == [configured, "0x" + word(TREASURY)]
                    and log["data"] == "0x" + word(RATE) + word(LIMIT) for log in logs),
                "Missing configuration event")
        gas, price = decimal(receipt["gasUsed"]), decimal(receipt["effectiveGasPrice"])
        require(0 < gas <= step["gas"] and 0 < price <= prior.MAX_PRICE, "Unexpected deployment charge")
        return {**step, "block": decimal(receipt["blockNumber"]), "blockHash": block["hash"],
                "gasUsed": gas, "paidWei": str(gas * price)}


def run(launch, interactive):
    path = launch.parent / "stardust-reserve-create-143.json"
    require(not launch.is_symlink() and not path.is_symlink(), "Unexpected journal link")
    key = launch.parent / "deployer" if interactive else None
    if interactive:
        require(sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty() and key.is_file()
                and not key.is_symlink(), "Use Terminal and the encrypted deployer directly")
    builds = {**base.artifacts(), NAME: build()}
    nodes = [Sale(launch, path, key, builds, Rpc(url)) for url in ENDPOINTS]
    for n in nodes:
        n.args.signing_attempts = 3
    print("Dormant reserve and paused sale only. No mint. 2,000 SDUST per USDC. Treasury", TREASURY, flush=True)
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

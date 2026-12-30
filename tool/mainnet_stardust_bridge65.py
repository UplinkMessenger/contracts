#!/usr/bin/env python3
"""Create only the pending replacement bridge. Does not switch the live token minter. No inventory, role or Safe changes."""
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
import mainnet_collectibles as base
import mainnet_stardust_registrar as prior
from mainnet_collectibles import data_hash, decimal, require, word
from mainnet_safe import keccak
from stardust_plan import TREASURY, SAFE

NAME = "StardustBridgeV2"
NONCE = 36
TARGET = "0x7d7e02571e4d9e83592de7c1ed397de2dceda25e"
RUNTIME = "0xa422030931fd13ab37c12c3a73287437818b1ac9bf869754aa4b386fc9161db5"
CREATION = "c209f19c7a24f043163418560b220fae051b9f7049a3ec1423a2541c5cfcf784"
MAX_CLAIM = 500_000 * 10**18
LIMIT = 6_500_000 * 10**18
GAS = 1_900_000
ENDPOINTS = ("https://rpc.monad.xyz", "https://rpc3.monad.xyz")
LAUNCH = Path.home() / ".config/uplink/monad-usernames-143/username-launch.json"
SIGNER = base.address(pilot.MANIFEST["voucherSigner"])
GUARDIAN = base.address(pilot.MANIFEST["guardian"])
PARAMS = dict(contract=NAME, address=TARGET, codeHash=RUNTIME, chain=143, nonce=NONCE,
              token=prior.TOKEN, signer=SIGNER, guardian=GUARDIAN, owner=SAFE,
              maxClaimBaseUnits=str(MAX_CLAIM), dailyLimitBaseUnits=str(LIMIT),
              hardLimitBaseUnits=str(LIMIT), inputSha256=CREATION)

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
    args = [prior.TOKEN, SIGNER, GUARDIAN, SAFE, MAX_CLAIM, LIMIT, LIMIT]
    return obj["bytecode"]["object"] + "".join(word(arg) for arg in args)


def build():
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(["forge", "build", "--offline", "--no-cache", "--quiet", "--out", out,
                        "src/" + NAME + ".sol"], cwd=base.ROOT, env=base.ENV, check=True)
        obj = json.loads((Path(out) / (NAME + ".sol") / (NAME + ".json")).read_text())
    require(data_hash(creation(obj)) == CREATION, "Unexpected creation code or bridge terms")
    return obj


def validate(step):
    require(all(step[k] == v for k, v in PARAMS.items()) and 21000 <= step["gas"] <= GAS
            and step["maxFeePerGas"] == prior.MAX_PRICE
            and 0 <= step["maxPriorityFeePerGas"] <= 2 * base.GWEI,
            "Unexpected bridge, deployment terms or fee")


class Replacement(prior.Registrar):
    def init(self, name):
        return creation(self.builds[name]) if name == NAME else super().init(name)

    def preflight(self):
        require(self.verify_safe() == 11, "Safe nonce changed. Review the intervening action first")
        self.pins()

        for field, expected in dict(owner=SAFE, token=prior.TOKEN, paused=0, maxPerClaim=pilot.AMOUNT,
                                    dailyMintCap=pilot.REWARDS, pendingDailyMintCap=650000 * pilot.UNIT,
                                    pendingMaxPerClaim=pilot.AMOUNT, pendingLimitsAt=1799259700).items():
            require(self.read(pilot.BRIDGE, pilot.selector(field + "()")) == "0x" + word(expected),
                    "Bridge proposal changed: " + field)
        require(self.read(prior.TOKEN, pilot.selector("minter()")) == "0x" + word(pilot.BRIDGE), "Wrong minter")
        require(self.read(prior.TOKEN, pilot.selector("pendingMinter()")) == "0x" + word(0),
                "Another minter is already pending")
        require(self.read(pilot.BRIDGE, pilot.selector("signer()")) == "0x" + word(SIGNER) and
                self.read(pilot.BRIDGE, pilot.selector("guardian()")) == "0x" + word(GUARDIAN),
                "Live bridge roles have changed")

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
                "Missing or unexpected bridge deployment")
        tx = self.rpc("eth_getTransactionByHash", txid)
        self.check_tx(step, tx)
        require(tx["hash"].lower() == txid and tx["blockHash"] == block["hash"], "Wrong sale transaction")
        self.pins()
        code = self.rpc("eth_getCode", TARGET, self.at)
        require(keccak(code) == RUNTIME and data_hash(code) == step["runtimeSha256"], "Wrong live bridge code")
        fields = dict(owner=SAFE, token=prior.TOKEN, signer=SIGNER, guardian=GUARDIAN, maxPerClaim=MAX_CLAIM,
                      dailyMintCap=LIMIT, hardDailyCap=LIMIT, pendingLimitsAt=0, pendingSignerAt=0,
                      paused=0, ROLE_DELAY=604800, ROLE_WINDOW=2592000)
        for field, expected in fields.items():
            require(self.read(TARGET, pilot.selector(field + "()")) == "0x" + word(expected),
                    "Wrong replacement bridge field " + field)
        logs = [log for log in receipt["logs"] if log["address"].lower() == TARGET and not log.get("removed")]
        changed = keccak("0x" + b"LimitsChanged(uint256,uint256)".hex())
        require(any(log["topics"] == [changed] and log["data"] == "0x" + word(MAX_CLAIM) + word(LIMIT)
                    for log in logs), "Missing initial limits")
        gas, price = decimal(receipt["gasUsed"]), decimal(receipt["effectiveGasPrice"])
        require(0 < gas <= step["gas"] and 0 < price <= prior.MAX_PRICE, "Unexpected deployment charge")
        return {**step, "block": decimal(receipt["blockNumber"]), "blockHash": block["hash"],
                "gasUsed": gas, "paidWei": str(gas * price)}


def run(launch, interactive):
    path = launch.parent / "stardust-bridge65-create-143.json"
    require(not launch.is_symlink() and not path.is_symlink(), "Unexpected journal link")
    key = launch.parent / "deployer" if interactive else None
    if interactive:
        require(sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty() and key.is_file()
                and not key.is_symlink(), "Use Terminal and the encrypted deployer directly")
    builds = {**base.artifacts(), NAME: build()}
    nodes = [Replacement(launch, path, key, builds, Rpc(url)) for url in ENDPOINTS]
    for n in nodes:
        n.args.signing_attempts = 3
    print("Replacement bridge only. 500,000 per claim, 6,500,000 per day and hard cap. No mint or switch. Payer", TREASURY, flush=True)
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

#!/usr/bin/env python3
"""One pinned Monad deployment, initial reserve and optional Safe unpause. Read-only by default."""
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
import mainnet_safe as safe
from mainnet_collectibles import cast, data_hash, decimal, require, word
from mainnet_safe import keccak
from mainnet_batch import COLLECTION, TREASURY, together
from stardust_plan import SAFE, PAYER, OWNERS

NAME = "UplinkStardustRegistrar"
TOKEN = "0x6dea2dbd05c2d5d535c861decc7d3c13263f93fd"
SDUST_RUNTIME_KECCAK = "0x4e9a8af8f7e04e91307ebe127bf174809ac7c79cc2fda796139c67b87b28545d"
TARGET = "0xa1a72f5f9627564996b74ff770f470410e53ac04"
CODE_HASH = "0xe82fe006d95d70a77af79fb3ef6258e3aed3564880527c767c3940b391247bea"
INPUT_HASH = "1b36dc5f1bce30a3d7fa056d98e22cd3eba6fe20e363d66c35c06b548705afc6"
LIMIT, CREDIT = 300, 50_000_000_000_000_000
RESERVE = 5 * (10**18 + CREDIT)
NONCE, SAFE_NONCE = 26, 4
GAS = 4_867_088
MAX_PRICE = 120 * base.GWEI
PARAMS = dict(chain=143, address=TARGET, contract=NAME, collection=COLLECTION,
              token=TOKEN, payer=PAYER, treasury=TREASURY, dailyLimit=LIMIT,
              linkCreditWei=str(CREDIT), codeHash=CODE_HASH, nonce=NONCE)
FUND = "0xb60d4288"
UNPAUSE = "3f4ba83a"
TOKEN_WORDS = {"8da5cb5b": SAFE, "e8edc816": PAYER, "5c975abb": 0,
               "452a9320": "0x52f6207ef126f73cd4cd0d490d7413a99aff68a8",
               "07546172": "0x211f5e951216646ff25ab48e36a873085b2863ee"}


def build():
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(["forge", "build", "--offline", "--no-cache", "--quiet", "--out", out,
                        "src/" + NAME + ".sol"], cwd=base.ROOT, env=base.ENV, check=True)
        obj = json.loads((Path(out) / (NAME + ".sol") / (NAME + ".json")).read_text())
        require(data_hash(creation(obj)) == INPUT_HASH, "Unreviewed compiler output or constructor parameters")
        return obj


def creation(obj):
    args = (COLLECTION, TOKEN, PAYER, LIMIT, CREDIT)
    return obj["bytecode"]["object"] + "".join(word(v) for v in args)


class Unpause(safe.Call):
    """Only CALL to the pinned companion with no value, refund, role or delegate operation."""
    def __init__(self):
        self.nonce, self.action = SAFE_NONCE, "unpause"
        self.target, self.data = TARGET, UNPAUSE
        args = word(TARGET) + word(0)
        fields = args + keccak("0x" + self.data)[2:] + word(0) * 6 + word(self.nonce)
        self.digest = keccak("0x1901" + safe.domain(SAFE)[2:] + keccak("0x" + safe.TX_TYPE + fields)[2:])
        self.head = args + word(320) + word(0) * 6
        self.tail = safe.blob(self.data)


def bounded_gas(estimate, cap):
    gas = (estimate * 115 + 99) // 100
    require(21000 <= estimate <= gas <= cap, "Gas outside rehearsed limits")
    return gas


def check_fund(step, tx):
    require(step["nonce"] == NONCE + 1 and 21000 <= step["gas"] <= 80000
            and step["maxFeePerGas"] == MAX_PRICE and 0 <= step["maxPriorityFeePerGas"] <= 2 * base.GWEI,
            "Funding terms outside limits")
    expected = {k: step[k] for k in ("gas", "maxFeePerGas", "maxPriorityFeePerGas", "nonce")}
    expected.update(type=2, value=RESERVE, chainId=143)
    require(all(decimal(tx[k]) == v for k, v in expected.items())
            and tx.get("signer", tx.get("from", "")).lower() == TREASURY
            and tx["to"].lower() == TARGET and tx["input"].lower() == FUND
            and not tx.get("accessList"), "Wrong fund() transaction")


class Registrar(batch.Companion):
    def init(self, name):
        if name == NAME:
            return creation(self.builds[NAME])
        return super().init(name)

    def call(self, action, nonce):
        if action != "unpause":
            return super().call(action, nonce)
        result = Unpause()
        require(nonce == result.nonce and self.read(SAFE, result.getter()) == result.digest,
                "Safe unpause proposal changed")
        return result

    def pins(self):
        self.validate_registry()
        require(self.safe == SAFE and self.args.deployer == TREASURY
                and keccak("0x" + "".join(a[2:] for a in sorted(self.state["members"]))) == OWNERS,
                "Unexpected owners or deployer")
        require(keccak(self.rpc("eth_getCode", TOKEN, self.at)) == SDUST_RUNTIME_KECCAK, "Token code mismatch")
        for selector, expected in TOKEN_WORDS.items():
            require(self.read(TOKEN, selector) == "0x" + word(expected), "Token role or pause changed")
        require(self.rpc("eth_getCode", PAYER, self.at) == "0x" and
                self.rpc("eth_getCode", TREASURY, self.at) == "0x", "Expected ordinary signing wallets")

    def terms(self, tx, cap, value):
        gas = bounded_gas(decimal(self.rpc("eth_estimateGas", tx)), cap)
        tip = decimal(self.rpc("eth_maxPriorityFeePerGas"))
        price = decimal(self.rpc("eth_getBlockByNumber", "latest", False)["baseFeePerGas"])
        require(0 < price and 0 <= tip <= 2 * base.GWEI and tip + price <= MAX_PRICE, "Fee outside limits")
        require(decimal(self.rpc("eth_getBalance", TREASURY, self.at)) >= value + gas * MAX_PRICE,
                "Insufficient finalized balance")
        return dict(gas=gas, maxFeePerGas=MAX_PRICE, maxPriorityFeePerGas=tip)

    def quote(self):
        self.pins()
        require(self.nonce() == NONCE and self.predict(NONCE) == TARGET and
                self.rpc("eth_getCode", TARGET, "latest") == "0x", "Deployment address or nonce changed")
        tx = {"from": TREASURY, "nonce": hex(NONCE), "value": "0x0", "data": self.init(NAME)}
        terms = self.terms(tx, GAS, 0)
        code = self.rpc("eth_call", {**tx, "gas": hex(terms["gas"])}, self.at)
        base.check_runtime(self.builds[NAME], code)
        require(keccak(code) == CODE_HASH, "Rehearsed runtime mismatch")
        return {**PARAMS, **terms, "runtimeSha256": data_hash(code)}

    def verify_runtime(self, paused):
        code = self.rpc("eth_getCode", TARGET, self.at)
        require(keccak(code) == CODE_HASH, "Unverified registrar runtime")
        values = {"token": TOKEN, "treasury": TREASURY, "payer": PAYER, "collection": COLLECTION,
                  "dailyLimit": LIMIT, "linkGasCredit": CREDIT, "PRICE": 10**18,
                  "COST": 5000 * 10**18, "SALE_FEE_BPS": 300, "MIN_SALE_PRICE": 5000 * 10**18}
        if paused is not None:
            values["paused"] = int(paused)
        for field, value in values.items():
            require(self.read(TARGET, self.builds[NAME]["methodIdentifiers"][field + "()"]) == "0x" + word(value),
                    "Unexpected registrar field " + field)
        return data_hash(code)

    def receipt(self, step, to):
        txid = step["tx"]
        require(re.fullmatch("0x[0-9a-f]{64}", txid), "Invalid journal transaction hash")
        receipt = self.rpc("eth_getTransactionReceipt", txid)
        if not receipt or decimal(receipt["blockNumber"]) > self.height:
            return None
        block = self.rpc("eth_getBlockByNumber", receipt["blockNumber"], False)
        require(decimal(receipt["status"]) == 1 and receipt["transactionHash"].lower() == txid
                and receipt["from"].lower() == TREASURY and receipt["blockHash"] == block["hash"]
                and (receipt["to"] or "").lower() == to, "Wrong receipt or unsuccessful transaction")
        tx = self.rpc("eth_getTransactionByHash", txid)
        require(tx["hash"].lower() == txid and tx["blockHash"] == block["hash"], "Wrong transaction")
        if to == TARGET:
            check_fund(step, tx)
        elif to == SAFE:
            self.verify_action(step)
        else:
            require(receipt["contractAddress"].lower() == TARGET, "Unexpected deployment address")
            self.check_tx(step, tx)
        gas, price = decimal(receipt["gasUsed"]), decimal(receipt["effectiveGasPrice"])
        require(0 < gas <= step["gas"] and 0 < price <= MAX_PRICE, "Unexpected transaction fee")
        return {**step, "block": decimal(receipt["blockNumber"]), "blockHash": block["hash"],
                "gasUsed": gas, "paidWei": str(gas * price)}

    def finalized(self, step):
        require(all(step[k] == v for k, v in PARAMS.items()) and 0 < step["gas"] <= GAS
                and step["maxFeePerGas"] == MAX_PRICE and 0 <= step["maxPriorityFeePerGas"] <= 2 * base.GWEI,
                "Unknown deployment record")
        self.network()
        result = self.receipt(step, "")
        if result:
            self.pins()
            require(self.verify_runtime(None) == step["runtimeSha256"], "Wrong deployment")
        return result

    def funding(self):
        self.network()
        self.pins()
        self.verify_runtime(True)
        require(self.nonce() == NONCE + 1 and decimal(self.rpc("eth_getBalance", TARGET, "latest")) == 0,
                "Check existing funding before proceeding")
        tx = {"from": TREASURY, "to": TARGET, "value": hex(RESERVE), "data": FUND}
        require(self.rpc("eth_call", tx, self.at) == "0x", "Funding simulation failed")
        return dict(action="fund", address=TARGET, chain=143, nonce=NONCE + 1, valueWei=str(RESERVE),
                    **self.terms(tx, 80000, RESERVE))

    def proposal(self):
        require(self.verify_safe() == SAFE_NONCE, "Safe nonce changed")
        self.pins()
        self.verify_runtime(True)
        require(decimal(self.rpc("eth_getBalance", TARGET, self.at)) == RESERVE, "Incorrect reserve")
        return self.call("unpause", SAFE_NONCE).digest


def sign_fund(key, step):
    require(input("Type FUND 5.25 to call fund() on the verified registrar: ") == "FUND 5.25", "Cancelled")
    raw = cast("mktx", "--from", TREASURY, "--keystore", str(key.resolve()), "--chain", "143",
               "--no-proxy", "--rpc-url", "http://127.0.0.1:0", "--nonce", str(step["nonce"]),
               "--gas-limit", str(step["gas"]), "--gas-price", str(step["maxFeePerGas"]),
               "--priority-gas-price", str(step["maxPriorityFeePerGas"]), "--value", str(RESERVE),
               TARGET, FUND, terminal=True, attempts=3)
    parsed = json.loads(cast("decode-transaction", "--json", data=raw))
    tx = parsed.get("data", parsed)
    check_fund(step, tx)
    return tx["hash"].lower(), raw


def submit(nodes, path, step, signed, fresh):
    txid, raw = signed
    require(txid == keccak(raw) and together(nodes, fresh) == step, "Changed terms. Nothing submitted")
    require(not path.exists() and not path.is_symlink(), "Already recorded. Verify without resending")
    step = {**step, "tx": txid}
    base.save(path, step)
    print("Transaction", txid, flush=True)
    require(nodes[0].rpc("eth_sendRawTransaction", raw).lower() == txid,
            "Unexpected transaction hash. Do not resend")
    for _ in range(45):
        time.sleep(2)
        if all(n.rpc("eth_getTransactionReceipt", txid) for n in nodes):
            if verify_step(nodes, path, step["action"]):
                return
    raise RuntimeError("Recheck finality without resending")


def verify_step(nodes, path, action):
    step = json.loads(path.read_text())
    require(step["action"] == action, "Unexpected journal action")
    def verify(node):
        node.network()
        result = node.receipt(step, TARGET if action == "fund" else SAFE)
        if result and action == "unpause":
            require(node.verify_safe() == SAFE_NONCE + 1, "Unexpected Safe state")
            node.verify_runtime(False)
        return result
    result = together(nodes, verify)
    if not result:
        return False
    base.save(path, result)
    print("Verified", action, result["tx"], "block", result["block"], "fee", result["paidWei"], "wei")
    return True


def activate(nodes, path, key, folder, owners):
    digest = together(nodes, lambda n: n.proposal())
    print("Safe", SAFE, "chain 143 nonce", SAFE_NONCE)
    print("Only CALL", TARGET, "unpause() 0x" + UNPAUSE, "zero MON, zero refund")
    print("Compare both signing prompts to this Safe transaction hash:", digest, flush=True)
    node = nodes[0]
    args = node.args
    roots = [folder / "signers" / ("Signer-" + str(i)) for i in owners]
    args.signer = [base.address((root / "address.txt").read_text().strip()) for root in roots]
    args.owner_keystore = [root / "key" for root in roots]
    args.payer_keystore = key
    safe.check_keys(args, path)
    print("Owners", *args.signer)
    require(input("Type UNPAUSE to request both Safe signatures, or Return to leave paused: ") == "UNPAUSE",
            "Registrar remains paused")
    sigs = safe.owner_signatures(args, digest)
    call = Unpause()
    payload = call.execute(sigs)
    def plan(n):
        require(n.proposal() == digest, "Safe proposal changed")
        n.args.max_gas = 350000
        n.args.max_fee_gwei = 120
        return n.plan(call, payload)
    step = together(nodes, plan)
    print("Submit via deployer to Safe, zero value. Maximum gas cost", step["gas"] * MAX_PRICE / 10**18, "MON")
    submit(nodes, path, step, node.sign_payer(step, payload), plan)


def run(launch, interactive, owners):
    folder = launch.parent
    create, fund, enable = [folder / ("stardust-usernames-" + stage + "-143.json")
                            for stage in ("create", "fund", "enable")]
    require(not any(f.is_symlink() for f in (launch, create, fund, enable)), "Unexpected journal link")
    require(not enable.exists() or fund.exists(), "Missing funding journal")
    require(not fund.exists() or create.exists(), "Missing deployment journal")
    key = folder / "deployer"
    if interactive:
        require(sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()
                and key.is_file() and not key.is_symlink(), "Use Terminal and the original encrypted deployer")
    builds = {**base.artifacts(), NAME: build()}
    nodes = [Registrar(launch, create, key if interactive else None, builds, base.Rpc(url))
             for url in batch.ENDPOINTS]
    for node in nodes:
        node.args.signing_attempts = 3
    if create.exists():
        result = together(nodes, lambda n: n.finalized(json.loads(create.read_text())))
        require(result, "Pending creation. Never resend")
        base.save(create, result)
        print("Verified deployment", result["address"], result["tx"], "fee", result["paidWei"], "wei")
    else:
        print("Deploy paused on Monad 143. 300 purchases per UTC day, 0.05 MON link credit.")
        print("Expected address", TARGET, "and code hash", CODE_HASH, flush=True)
        batch.run(nodes, create, interactive)
        if not interactive:
            print("Expected Safe hash", together(nodes, lambda n: n.call("unpause", SAFE_NONCE).digest))
            return
    if fund.exists():
        require(verify_step(nodes, fund, "fund"), "Funding pending. Never resend")
    else:
        step = together(nodes, lambda n: n.funding())
        print("Initial reserve from", TREASURY, "to", TARGET, "5.25 MON via fund()")
        print("Maximum funding fee", step["gas"] * MAX_PRICE / 10**18, "MON", flush=True)
        if not interactive:
            return
        submit(nodes, fund, step, sign_fund(key, step), lambda n: n.funding())
    if enable.exists():
        require(verify_step(nodes, enable, "unpause"), "Activation pending. Never resend")
    elif interactive:
        activate(nodes, enable, key, folder, owners)
    else:
        print("Paused and funded. Safe hash", together(nodes, lambda n: n.proposal()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--launch", required=True, type=Path, help="Original username-launch.json")
    parser.add_argument("--interactive", action="store_true", help="Review and sign each pending stage separately")
    parser.add_argument("--owners", type=int, choices=(1, 2, 3), nargs=2, default=(1, 2))
    args = parser.parse_args()
    require(len(set(args.owners)) == 2, "Choose distinct Safe owners")
    with open(str(args.launch) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args.launch, args.interactive, args.owners)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit(f"Stopped ({type(exc).__name__}). Check public journals before any further action.")

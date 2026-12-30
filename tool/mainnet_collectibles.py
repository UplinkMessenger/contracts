#!/usr/bin/env python3
"""Review or deploy one inactive Monad username contract. Read-only unless --broadcast is explicit."""

import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = "UplinkNamesMainnet"
MARKET = "UplinkCollectiblesMainnet"
USDC = "0x754704bc059f8c67012fed69bc8a327a5aafb603"
CHAIN = 143
GWEI = 10**9
ZERO = "0x" + "0" * 40
# SHA-256 of the raw solc 0.8.24 creation code, before constructor arguments.
PINS = {
    DIRECTORY: "61fa91d16ae6c0e0217680ef2acfdf091fb45f6a19969a380bc92ff9df320925",
    MARKET: "c70db09cf4a6e9afe2b115e5f44eb2595788763d954dcba59cb69ce7bb8ff84d",
}
ENV = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "TERM") if k in os.environ}


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def address(value):
    if not re.fullmatch("0x[0-9a-fA-F]{40}", value) or value.lower() == ZERO:
        raise argparse.ArgumentTypeError("Expected a nonzero 20-byte address")
    return value.lower()


def decimal(value):
    return int(value, 16)


def word(value):
    if isinstance(value, str):
        value = decimal(value)
    return f"{value:064x}"


def data_hash(code):
    require(re.fullmatch("0x[0-9a-fA-F]+", code), "Missing EVM bytecode")
    return hashlib.sha256(bytes.fromhex(code[2:])).hexdigest()


def signing_retries(args):
    return {"attempts": 3} if getattr(args, "signing_attempts", 1) == 3 else {}


def cast(*args, data=None, terminal=False, attempts=1):
    # Run outside any checkout or profile. Never inherit a wallet, password file or RPC environment.
    if attempts != 1:
        require(terminal and data is None and "--keystore" in args and 1 < attempts <= 3
                and (args[:1] == ("mktx",) or args[:2] == ("wallet", "sign")),
                "Retries only apply to local interactive signing")
    with tempfile.TemporaryDirectory() as tmp:
        for attempt in range(attempts):
            if attempt:
                print(f"Local signing stopped. Try the same wallet again ({attempt + 1}/{attempts}), or Ctrl-C to stop.", flush=True)
            proc = subprocess.run(["cast", *args], env={**ENV, "HOME": tmp}, cwd=tmp,
                                  input=data, text=True, stdout=subprocess.PIPE,
                                  stderr=None if terminal else subprocess.PIPE)
            if proc.returncode != 1:
                break
    require(proc.returncode == 0, "Cast stopped. No transaction sent by this tool.")
    return proc.stdout.strip()


def artifacts():
    # Never take executable input from a saved plan, caller-selected build or copied artifact.
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(["forge", "build", "--offline", "--no-cache", "--quiet", "--out", out,
                        "src/UplinkCollectiblesMainnet.sol"], cwd=ROOT, env=ENV, check=True)
        result = {}
        for name, expected in PINS.items():
            obj = json.loads((Path(out) / f"{name}.sol" / f"{name}.json").read_text())
            require(data_hash(obj["bytecode"]["object"]) == expected, f"Unreviewed {name} build")
            result[name] = obj
        return result


class Rpc:
    def __init__(self, url):
        self.url = urlsplit(url)
        require(self.url.scheme == "https" and self.url.hostname and not self.url.username
                and not self.url.password and not self.url.query and not self.url.fragment,
                "Use a public HTTPS RPC with no embedded credentials")

    def __call__(self, method, *params):
        conn = http.client.HTTPSConnection(self.url.hostname, self.url.port, timeout=20)
        try:
            body = json.dumps({"id": 1, "jsonrpc": "2.0", "method": method, "params": params})
            conn.request("POST", self.url.path or "/", body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            require(response.status == 200, f"RPC failed on {method}")
            reply = json.loads(response.read(2**20))
            require(reply.get("id") == 1 and "result" in reply and "error" not in reply,
                    f"RPC refused {method}")
            return reply["result"]
        finally:
            conn.close()


def check_runtime(obj, code):
    # Constructor immutables are the only permitted differences in the runtime template.
    runtime = obj["deployedBytecode"]
    raw = bytearray.fromhex(code[2:])
    for refs in runtime.get("immutableReferences", {}).values():
        for ref in refs:
            i, n = ref["start"], ref["length"]
            require(n == 32 and i + n <= len(raw), "Invalid immutable slot")
            raw[i:i + n] = bytes(n)
    require("0x" + raw.hex() == runtime["object"], "Unexpected deployed code")


def save(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        json.dump(value, tmp, indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


class Launch:
    def __init__(self, args, builds, rpc):
        self.args, self.builds, self.rpc = args, builds, rpc
        self.roles = {key: getattr(args, key) for key in ("owner", "guardian", "issuer", "deployer")}
        require(len(set(self.roles.values()) | {USDC}) == 5, "Owner, guardian, issuer and treasury must differ")
        self.state = {"chain": CHAIN, "roles": self.roles, "steps": []}
        if args.state.exists():
            saved = json.loads(args.state.read_text())
            require(saved["chain"] == CHAIN and saved["roles"] == self.roles, "State has different roles or chain")
            require([s["contract"] for s in saved["steps"]] == list(PINS)[:len(saved["steps"])],
                    "Unexpected deployment order")
            self.state = saved
        self.steps = self.state["steps"]

    def read(self, to, selector):
        return self.rpc("eth_call", {"to": to, "data": "0x" + selector}, self.at).lower()

    def network(self):
        require(decimal(self.rpc("eth_chainId")) == CHAIN, "Wrong chain. Expected Monad 143.")
        head = self.rpc("eth_getBlockByNumber", "finalized", False)
        require(-5 <= time.time() - decimal(head["timestamp"]) < 120, "Finalized block is stale")
        self.height = decimal(head["number"])
        self.at = {"blockHash": head["hash"], "requireCanonical": True}
        for account in (self.args.owner, USDC):
            require(self.rpc("eth_getCode", account, self.at) != "0x", "Safe or USDC has no code")
        require(self.read(USDC, "313ce567") == "0x" + word(6), "Unexpected USDC decimals")
        require(self.read(self.args.owner, "e75235b8") == "0x" + word(2), "Expected threshold 2")
        owners = self.read(self.args.owner, "a0e67e2b")
        require(len(owners) == 322 and owners.startswith("0x" + word(32) + word(3)), "Expected exactly 3 Safe owners")
        members = [decimal(owners[i:i + 64]) for i in range(130, 322, 64)]
        require(len(set(members)) == 3 and all(1 < m < 2**160 for m in members), "Invalid Safe members")
        roster = sorted(f"0x{m:040x}" for m in members)
        require(self.state.setdefault("members", roster) == roster, "Safe membership changed")
        print("Safe 2 of 3", self.args.owner, *roster)

    def init(self, name):
        args = (self.args.owner, self.args.guardian) if name == DIRECTORY else (
            self.steps[0]["address"], self.args.issuer, self.args.deployer)
        return self.builds[name]["bytecode"]["object"] + "".join(map(word, args))

    def predict(self, nonce):
        return address(cast("compute-address", self.args.deployer, "--nonce", str(nonce)))

    def nonce(self):
        counts = {decimal(self.rpc("eth_getTransactionCount", self.args.deployer, block))
                  for block in (self.at, "latest", "pending")}
        require(len(counts) == 1, "Sender has an unfinalized or pending transaction")
        return counts.pop()

    def plan(self):
        name = list(PINS)[len(self.steps)]
        nonce = self.nonce()
        target = self.predict(nonce)
        require(target not in {*self.roles.values(), USDC} and self.rpc("eth_getCode", target, "latest") == "0x",
                "Unexpected contract address")
        tx = {"from": self.args.deployer, "value": "0x0", "data": self.init(name), "nonce": hex(nonce)}
        estimate = decimal(self.rpc("eth_estimateGas", tx))
        limit = (estimate * 115 + 99) // 100
        require(0 < limit <= self.args.max_gas, "Deployment estimate plus margin exceeds gas cap")
        base = decimal(self.rpc("eth_getBlockByNumber", "latest", False)["baseFeePerGas"])
        tip = decimal(self.rpc("eth_maxPriorityFeePerGas"))
        cap = self.args.max_fee_gwei * GWEI
        require(0 < base and 0 <= tip and base + tip <= cap, "Network fees exceed configured limit")
        fee = min(2 * base + tip, cap)
        require(decimal(self.rpc("eth_getBalance", self.args.deployer, self.at)) >= fee * limit,
                "Insufficient finalized MON for the maximum fee")
        runtime = self.rpc("eth_call", {**tx, "gas": hex(limit)}, self.at)
        check_runtime(self.builds[name], runtime)
        return {"contract": name, "address": target, "nonce": nonce, "gas": limit,
                "maxFeePerGas": fee, "maxPriorityFeePerGas": tip, "runtimeSha256": data_hash(runtime)}

    def check_tx(self, step, tx):
        expected = {k: step[k] for k in ("gas", "maxFeePerGas", "maxPriorityFeePerGas", "nonce")}
        expected.update(type=2, value=0, chainId=CHAIN)
        require(all(decimal(tx[k]) == v for k, v in expected.items()), "Unexpected signed chain, value, fees or nonce")
        require(tx.get("signer", tx.get("from", "")).lower() == self.args.deployer and tx["to"] is None
                and tx["input"].lower() == self.init(step["contract"]) and not tx.get("accessList"),
                "Unexpected sender or contract creation data")
        require(re.fullmatch(r"0x[0-9a-fA-F]{64}", tx["hash"]), "Invalid transaction hash")

    def sign(self, step):
        require(sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty(),
                "Use Terminal directly without redirection")
        require(self.args.keystore.is_file() and self.args.keystore.resolve() != self.args.state.resolve(),
                "Choose a separate encrypted keystore file")
        expected = "DEPLOY " + step["contract"]
        require(input(f"Type {expected} to continue: ") == expected, "Cancelled")
        # Cast prompts for the password directly. Signed bytes never go in argv, state or logs.
        raw = cast("mktx", "--from", self.args.deployer, "--keystore", str(self.args.keystore.resolve()),
                   "--chain", str(CHAIN), "--no-proxy", "--rpc-url", "http://127.0.0.1:0",
                   "--gas-limit", str(step["gas"]), "--gas-price", str(step["maxFeePerGas"]),
                   "--priority-gas-price", str(step["maxPriorityFeePerGas"]), "--nonce", str(step["nonce"]),
                   "--value", "0", "--create", self.init(step["contract"]), terminal=True,
                   **signing_retries(self.args))
        parsed = json.loads(cast("decode-transaction", "--json", data=raw))
        tx = parsed.get("data", parsed)
        self.check_tx(step, tx)
        return tx["hash"], raw

    def verify(self, step, *, registrar=None, started=None):
        name, target, txid = step["contract"], step["address"], step["tx"]
        require(target == self.predict(step["nonce"]), "Incorrect CREATE address")
        receipt = self.rpc("eth_getTransactionReceipt", txid)
        require(receipt and decimal(receipt["status"]) == 1, "No successful receipt. Do not resend.")
        require(receipt["contractAddress"].lower() == target and receipt["from"].lower() == self.args.deployer
                and receipt["transactionHash"].lower() == txid, "Receipt mismatch")
        block = receipt["blockNumber"]
        require(decimal(block) <= self.height and self.rpc("eth_getBlockByNumber", block, False)["hash"]
                == receipt["blockHash"], "Receipt not finalized on this chain. Recheck later.")
        tx = self.rpc("eth_getTransactionByHash", txid)
        self.check_tx(step, tx)
        require(tx["hash"].lower() == txid and tx["blockHash"] == receipt["blockHash"], "Wrong transaction")
        code = self.rpc("eth_getCode", target, self.at)
        check_runtime(self.builds[name], code)
        require(data_hash(code) == step["runtimeSha256"], "Final runtime differs from creation simulation")
        fields = ({"owner": self.args.owner, "guardian": self.args.guardian, "registrar": 0,
                   "registrarNamed": 0, "pendingRegistrar": 0, "pendingOwner": 0, "paused": 0}
                  if name == DIRECTORY else
                  {"directory": self.steps[0]["address"], "treasury": self.args.deployer, "usdc": USDC,
                   "signer": self.args.issuer, "pendingSigner": 0, "enabled": 0, "active": 0,
                   "priorityStartsAt": 0, "priorityEndsAt": 0, "PRIORITY": 90 * 86400,
                   "MINT_PRICE": 10**18, "SALE_FEE_BPS": 300, "MIN_SALE_PRICE": 34})
        # Only the separate Safe launcher supplies a different, receipt-backed launch phase.
        if name == DIRECTORY and registrar is not None:
            fields.update(registrar=registrar, registrarNamed=1)
        if name == MARKET and started is not None:
            fields.update(enabled=1, active=1, priorityStartsAt=started, priorityEndsAt=started + 90 * 86400)
        for method, expected in fields.items():
            selector = self.builds[name]["methodIdentifiers"][method + "()"]
            require(self.read(target, selector) == "0x" + word(expected), f"Unexpected {name}.{method}")
        step["block"] = decimal(block)
        print("Verified", name, target, "block", step["block"], "runtime SHA-256", step["runtimeSha256"])

    def run(self):
        self.network()
        if self.args.resume_tx:
            require(self.steps and "block" not in self.steps[-1], "No pending step")
            self.steps[-1]["tx"] = self.args.resume_tx.lower()
        for step in self.steps:
            self.verify(step)
        if self.args.resume_tx:
            save(self.args.state, self.state)
            return
        if self.args.verify or len(self.steps) == 2:
            require(len(self.steps) == 2, "Both deployment receipts are required")
            print("Both contracts verified. Registrar unset. Activation and priority window disabled.")
            return
        step = self.plan()
        print("Public roles", json.dumps(self.roles), "(treasury = deployer)")
        print("Next contract", json.dumps(step))
        print("Maximum fee in wei", step["gas"] * step["maxFeePerGas"])
        if not self.args.broadcast:
            print("Read only. No signature or transaction requested.")
            return
        txid, raw = self.sign(step)
        self.network()
        require(self.nonce() == step["nonce"], "Sender nonce changed during review")
        for prior in self.steps:
            self.verify(prior)
        step["tx"] = txid
        self.steps.append(step)
        save(self.args.state, self.state)
        print("Transaction hash", txid, flush=True)
        require(self.rpc("eth_sendRawTransaction", raw).lower() == txid, "RPC hash mismatch. Do not resend.")
        for _ in range(45):
            receipt = self.rpc("eth_getTransactionReceipt", txid)
            if receipt:
                head = self.rpc("eth_getBlockByNumber", "finalized", False)
                if decimal(head["number"]) >= decimal(receipt["blockNumber"]):
                    self.network()
                    for item in self.steps:
                        self.verify(item)
                    save(self.args.state, self.state)
                    return
            time.sleep(2)
        raise RuntimeError("Finality pending. Recheck the same state without --broadcast.")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--rpc", required=True, help="Public HTTPS endpoint on Monad mainnet")
    for field in ("owner", "guardian", "issuer", "deployer"):
        p.add_argument("--" + field, required=True, type=address)
    p.add_argument("--state", required=True, type=Path, help="Public deployment journal")
    p.add_argument("--keystore", type=Path, help="Encrypted keystore file, only for broadcast")
    p.add_argument("--max-gas", type=int, default=8_000_000)
    p.add_argument("--max-fee-gwei", type=int, default=200)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--broadcast", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--resume-tx", help="Verify the finalized hash of an interrupted step")
    args = p.parse_args()
    require(args.broadcast == bool(args.keystore), "Only --broadcast requires --keystore")
    require(0 < args.max_gas <= 10_000_000 and 0 < args.max_fee_gwei <= 500, "Invalid gas or fee cap")
    require(not args.state.is_symlink() and args.state.parent.is_dir(), "Use a regular state path")
    if args.keystore:
        require(args.state.resolve() != args.keystore.resolve(), "Use a separate public journal")
    require(not args.resume_tx or re.fullmatch("0x[0-9a-fA-F]{64}", args.resume_tx), "Invalid receipt hash")
    rpc = Rpc(args.rpc)
    builds = artifacts()
    if args.broadcast or args.resume_tx:
        with open(str(args.state) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            Launch(args, builds, rpc).run()
    else:
        Launch(args, builds, rpc).run()


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except (Exception, KeyboardInterrupt):
        sys.exit("Stopped. Recheck the public journal and finality before any further action.")

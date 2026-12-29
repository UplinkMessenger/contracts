#!/usr/bin/env python3
"""Run a throwaway, loopback-only Uplink Collectibles chain. No external RPC or keys."""

import argparse
import hashlib
import http.client
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
CHAIN = 10143
USDC = "0x534b2f3A21130d7a60830c2Df862319e593943A3"
MON = "0x" + "00" * 20
# No inherited RPC, fork, deployment or signing environment.
ENV = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR") if key in os.environ}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def artifact(path):
    return json.loads((ROOT / "out" / (path + ".json")).read_text())


def word(value):
    if isinstance(value, str):
        value = int(value, 16)
    return value.to_bytes(32, "big").hex()


def data(contract, function, *args):
    return "0x" + contract["methodIdentifiers"][function] + "".join(map(word, args))


class Local:
    def __init__(self):
        with socket.socket() as sock:
            sock.bind((HOST, 0))
            self.port = sock.getsockname()[1]
        # Challenge the child with a unique genesis balance before sending *any* mutation.
        self.marker = "0x" + secrets.token_hex(20)
        self.child = subprocess.Popen([
            "anvil", "--host", HOST, "--port", str(self.port), "--chain-id", str(CHAIN),
            "--threads", "2", "--no-cors", "--prune-history",
            "--mnemonic-random", "--accounts", "6", "--balance", "100",
            "--fund-accounts", self.marker + ":1", "--quiet",
        ], cwd=ROOT, env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    def rpc(self, method, *args):
        if self.child.poll() is not None:
            lines = self.child.stderr.read().decode("utf-8", "replace").splitlines()
            error = next((line[:120] for line in lines if line.lower().startswith("error:")), "")
            raise RuntimeError("Local Anvil stopped unexpectedly. " + error)
        conn = http.client.HTTPConnection(HOST, self.port, timeout=5)
        try:
            body = json.dumps({"jsonrpc": "2.0", "method": method, "params": args, "id": 1})
            conn.request("POST", "/", body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            require(response.status == 200, "Anvil rejected " + method)
            reply = json.loads(response.read())
            # Do not echo RPC payloads or signatures in error messages.
            require("result" in reply, "Anvil failed " + method)
            return reply["result"]
        finally:
            conn.close()

    def ready(self):
        for _ in range(150):
            try:
                version = self.rpc("web3_clientVersion")
                break
            except ConnectionRefusedError:
                time.sleep(0.05)
        else:
            raise RuntimeError("Local Anvil did not start")
        require("anvil" in version.lower(), "Unexpected local node")
        require(int(self.rpc("eth_chainId"), 16) == CHAIN, "Wrong chain")
        balance = self.rpc("eth_getBalance", self.marker, "latest")
        require(int(balance, 16) == 10**18, "Unexpected local genesis")

    def send(self, sender, calldata, to=None, value=0):
        tx = {"from": sender, "data": calldata, "gas": hex(9_000_000), "value": hex(value)}
        if to is not None:
            tx["to"] = to
        txid = self.rpc("eth_sendTransaction", tx)
        for _ in range(100):
            receipt = self.rpc("eth_getTransactionReceipt", txid)
            if receipt is not None:
                require(receipt["status"] == "0x1", "Local transaction reverted")
                return receipt
            time.sleep(0.02)
        raise RuntimeError("Local transaction did not mine")

    def view(self, target, calldata):
        result = self.rpc("eth_call", {"to": target, "data": calldata}, "latest")
        return int(result, 16)

    def setup(self, local_admin):
        self.ready()
        buyer, registrar, recipient, owner, guardian, treasury = self.rpc("eth_accounts")
        names = artifact("UplinkNames.sol/UplinkNames")
        nft = artifact("UplinkCollectibles.t.sol/LocalAdminCollectibles" if local_admin
                       else "UplinkCollectibles.sol/UplinkCollectibles")
        token = artifact("UplinkCollectibles.t.sol/TestDollars")
        # The real contract recognizes only the testnet USDC address. Place a six-decimal
        # token there on this fresh chain. The mock has no bridge, backing or real value.
        self.rpc("anvil_setCode", USDC, token["deployedBytecode"]["object"])
        for account in (buyer, recipient):
            self.send(owner, data(token, "fund(address,uint256)", account, 100_000_000), USDC)
            require(self.view(USDC, data(token, "balanceOf(address)", account)) == 100_000_000, "Mock funding failed")
            require(int(self.rpc("eth_getBalance", account, "latest"), 16) == 100 * 10**18, "MON funding failed")
        directory = self.send(owner, names["bytecode"]["object"] + word(owner) + word(guardian))["contractAddress"]
        init = nft["bytecode"]["object"] + word(directory) + word(registrar) + word(treasury)
        if local_admin:
            init += word(buyer)
        contract = self.send(owner, init)["contractAddress"]
        self.send(owner, data(names, "setRegistrar(address)", contract), directory)
        require(self.view(contract, data(nft, "active()")) == 1, "Inactive adapter")
        require(self.view(contract, data(nft, "signer()")) == int(registrar, 16), "Wrong signer")
        require(self.view(contract, data(nft, "usdc()")) == int(USDC, 16), "Wrong USDC")
        return {
            "rpc": f"http://{HOST}:{self.port}", "chainId": CHAIN, "localOnly": True,
            "contract": contract, "directory": directory, "usdc": USDC,
            "buyer": buyer, "registrar": registrar, "recipient": recipient,
            "buyerIndex": 0, "registrarIndex": 1, "recipientIndex": 2, "localAdmin": local_admin,
            "chainTime": int(self.rpc("eth_getBlockByNumber", "latest", False)["timestamp"], 16),
        }

    def stop(self):
        if self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()


def smoke_test(node, conf):
    """Exercise the same unlocked account API as a local app launch. Leaves no persistent state."""
    nft = artifact("UplinkCollectibles.sol/UplinkCollectibles")
    token = artifact("UplinkCollectibles.t.sol/TestDollars")
    contract, buyer, signer = conf["contract"], conf["buyer"], conf["registrar"]
    deadline = conf["chainTime"] + 300
    local_admin = conf["localAdmin"]
    matt = "0x" + hashlib.sha256(b"ghost-name v1|matt").hexdigest()
    protected = node.view(contract, data(nft, "protectedName(bytes32)", matt))
    require(protected == int(not local_admin), "Unexpected local name policy")
    first = "matt" if local_admin else "demo_mon"
    for handle, currency, amount in ((first, MON, 10**18), ("demo_usdc", USDC, 10**6)):
        key = "0x" + hashlib.sha256(("ghost-name v1|" + handle).encode()).hexdigest()
        typed = {
            "types": {
                "EIP712Domain": [
                    {"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                    {"name": "chainId", "type": "uint256"}, {"name": "verifyingContract", "type": "address"},
                ],
                "Mint": [
                    {"name": "nameKey", "type": "bytes32"}, {"name": "buyer", "type": "address"},
                    {"name": "currency", "type": "address"}, {"name": "price", "type": "uint256"},
                    {"name": "nonce", "type": "uint256"}, {"name": "deadline", "type": "uint64"},
                ],
            },
            "domain": {"name": "Uplink Collectibles", "version": "1", "chainId": CHAIN, "verifyingContract": contract},
            "primaryType": "Mint",
            "message": {"nameKey": key, "buyer": buyer, "currency": currency, "price": str(amount),
                        "nonce": "0", "deadline": deadline},
        }
        sig = node.rpc("eth_signTypedData_v4", signer, typed)
        require(len(sig) == 132, "Unexpected signature width")
        if currency == USDC:
            node.send(buyer, data(token, "approve(address,uint256)", contract, amount), USDC)
        call = data(nft, "mint(bytes32,address,uint256,uint64,bytes)", key, currency, amount, deadline, 160)
        call += word(65) + sig[2:].ljust(192, "0")
        node.send(buyer, call, contract, amount if currency == MON else 0)
        require(node.view(contract, data(nft, "ownerOf(uint256)", key)) == int(buyer, 16), "Wrong buyer")
    print(f"Local MON (@{first}) and mock USDC checkouts passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json-out", type=Path, help="Also write public settings to a new file.")
    parser.add_argument("--local-admin", action="store_true",
                        help="Allow the synthetic buyer to mint @matt in the mock-only fixture.")
    parser.add_argument("--smoke-test", action="store_true", help="Test two local mints and exit.")
    args = parser.parse_args()
    if not (ROOT / "node_modules/@openzeppelin/contracts").is_dir():
        parser.error("Run npm ci --ignore-scripts in the contracts checkout first.")
    subprocess.run(["forge", "build", "--offline", "--threads", "2", "--quiet", "test/UplinkCollectibles.t.sol"],
                   cwd=ROOT, env=ENV, stdout=subprocess.DEVNULL, check=True)
    node = Local()
    try:
        def stop(_sig, _frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGHUP, stop)
        conf = node.setup(args.local_admin)
        if args.smoke_test:
            smoke_test(node, conf)
            return
        message = json.dumps(conf, separators=(",", ":"))
        if args.json_out:
            with args.json_out.open("x") as out:
                out.write(message + "\n")
        print(message, flush=True)
        node.child.wait()
    except KeyboardInterrupt:
        pass
    finally:
        node.stop()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))

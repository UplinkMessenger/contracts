#!/usr/bin/env python3
"""Verify, appoint or activate Uplink names using a canonical 2-of-3 SafeL2 on Monad."""

import argparse
import fcntl
import json
from pathlib import Path
import re
import sys
import time

import mainnet_collectibles as launch
from mainnet_collectibles import CHAIN, GWEI, address, data_hash, decimal, require, word

SINGLETON = "0x29fcb43b46531bca003ddc8fcb67ffe91900c762"
HANDLER = "0xfd0732dc9e303f09fcef3a7388ad10a83459ec99"
PROXY_HASH = "0xd7d408ebcd99b2b70be43e20253d6d92a8ea8fab29bd3be7f55b10032331fb4c"
SINGLETON_HASH = "0xb1f926978a0f44a2c0ec8fe822418ae969bd8c3f18d61e5103100339894f81ff"
HANDLER_HASH = "0x7c6007a5d711cea8dfd5d91f5940ec29c7f200fe511eb1fc1397b367af3c42f9"
HANDLER_SLOT = "0x6c9a6c4a39284e37ed1cf53d337577d14212a4870fb976a4366c693b939918d5"
GUARD_SLOT = "0x4a204f620c8c5ccdca3fd54d003badd85ba500436a431f0cbda4f558c93c34c8"
SUCCESS = "0x442e715f626346e8c54381002da614f62bee8d27386535b2521ec8540898556e"
FAILURE = "0x23428b18acfb3ea64b08dc0c1d296ea9c09702c09083ca5272e64d115b687d23"
DOMAIN_TYPE = "47e79534a245952e8b16893a336b85a3d9ea9fa8c573f3d803afb92a79469218"
TX_TYPE = "bb8310d486368db6bd6f849402fdd73ad53d316b5a4b2644ad6efe0f941286d8"
ACTIONS = ("appoint", "activate")


def keccak(data):
    return launch.cast("keccak", data=data).lower()


def blob(data):
    return word(len(data) // 2) + data.ljust((len(data) + 63) // 64 * 64, "0")


def domain(safe):
    return keccak("0x" + DOMAIN_TYPE + word(CHAIN) + word(safe))


class Call:
    """No arbitrary target, delegatecall, value, reimbursement, batch or signature preapproval."""

    def __init__(self, action, safe, directory, market, nonce):
        require(action in ACTIONS, "Unknown Safe operation")
        self.action, self.nonce = action, nonce
        self.target, self.data = ((directory, "faab9d39" + word(market)) if action == "appoint"
                                  else (market, "0f15f4c0"))
        args = word(self.target) + word(0)
        # operation = CALL, safeTxGas/baseGas/gasPrice/gasToken/refundReceiver all zero.
        fields = args + keccak("0x" + self.data)[2:] + word(0) * 6 + word(nonce)
        self.digest = keccak("0x1901" + domain(safe)[2:] + keccak("0x" + TX_TYPE + fields)[2:])
        self.head = args + word(320) + word(0) * 6
        self.tail = blob(self.data)

    def getter(self):
        return "d8d11f78" + self.head + word(self.nonce) + self.tail

    def execute(self, signatures):
        require(re.fullmatch("[0-9a-f]{260}", signatures), "Expected two Safe signatures")
        return "0x6a761202" + self.head + word(320 + len(self.tail) // 2) + self.tail + blob(signatures)


def check_keys(args, journal):
    require(sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty(),
            "Use Terminal directly without redirection")
    require(len(args.signer) == len(args.owner_keystore) == 2 and args.payer_keystore
            and len(set(args.signer)) == 2 and set(args.signer).issubset(args.members),
            "Choose exactly two different Safe owners and the deployer keystore")
    protected = (args.state.resolve(), journal.resolve(), Path(str(args.state) + ".lock").resolve())
    for path in [*args.owner_keystore, args.payer_keystore]:
        require(path.is_file() and path.resolve() not in protected, "Choose separate encrypted keystore files")
    require(not args.owner_keystore[0].samefile(args.owner_keystore[1]), "Duplicate owner keystore")


def owner_signatures(args, digest):
    signatures = {}
    for owner, key in zip(args.signer, args.owner_keystore):
        print("Safe owner", owner, "signing", digest, flush=True)
        sig = launch.cast("wallet", "sign", "--keystore", str(key.resolve()), "--no-hash", digest,
                          terminal=True, **launch.signing_retries(args)).lower()
        require(re.fullmatch("0x[0-9a-f]{130}", sig), "Expected a 65-byte signature")
        v = decimal(sig[-2:])
        if v in (0, 1):
            sig = sig[:-2] + f"{v + 27:02x}"
        require(sig[-2:] in ("1b", "1c"), "Invalid Safe signature mode")
        launch.cast("wallet", "verify", "--address", owner, "--no-hash", digest, sig)
        signatures[owner] = sig[2:]
    return "".join(signatures[k] for k in sorted(signatures))


class Safe(launch.Launch):
    def __init__(self, args, builds, rpc):
        require(args.state.is_file() and not args.state.is_symlink(), "Choose an existing launch journal")
        state = json.loads(args.state.read_text())
        for k in ("owner", "guardian", "issuer"):
            setattr(args, k, address(state["roles"][k]))
        super().__init__(args, builds, rpc)
        require(len(self.steps) == 2 and all("block" in s for s in self.steps), "Verify both deployments first")
        require(sorted(args.members) == self.state["members"] and len(set(args.members)) == 3,
                "Public Safe owners differ from launch record")
        self.directory, self.market = [address(step["address"]) for step in self.steps]
        self.safe = args.owner
        self.path = Path(str(args.state) + ".safe.json")
        require(not self.path.is_symlink(), "Use a regular Safe journal")
        self.actions = json.loads(self.path.read_text()) if self.path.exists() else []
        require([s["action"] for s in self.actions] == list(ACTIONS[:len(self.actions)]),
                "Invalid Safe journal order")

    def verify_safe(self):
        self.network()
        for addr, expected in ((self.safe, PROXY_HASH), (SINGLETON, SINGLETON_HASH), (HANDLER, HANDLER_HASH)):
            require(keccak(self.rpc("eth_getCode", addr, self.at)) == expected, "Unexpected Safe runtime")
        require(self.read(self.safe, "a619486e") == "0x" + word(SINGLETON), "Unexpected Safe singleton")
        require(self.read(self.safe, "ffa1ad74") == "0x" + word(32) + word(5) + "312e342e31".ljust(64, "0"),
                "Expected SafeL2 version 1.4.1")
        for slot, expected in ((HANDLER_SLOT, HANDLER), (GUARD_SLOT, 0)):
            require(self.rpc("eth_getStorageAt", self.safe, slot, self.at).lower() == "0x" + word(expected),
                    "Unexpected Safe fallback handler or guard")
        require(self.read(self.safe, "cc2f8452" + word(1) * 2) == "0x" + word(64) + word(1) + word(0),
                "Enabled Safe modules are unsupported")
        require(self.read(self.safe, "f698da25") == domain(self.safe), "Unexpected Safe domain")
        return decimal(self.read(self.safe, "affed0e0"))

    def call(self, action, nonce):
        call = Call(action, self.safe, self.directory, self.market, nonce)
        require(self.read(self.safe, call.getter()) == call.digest, "Safe EIP-712 transaction hash mismatch")
        return call

    def check_outer(self, step, tx):
        expected = {k: step[k] for k in ("gas", "maxFeePerGas", "maxPriorityFeePerGas", "nonce")}
        expected.update(type=2, value=0, chainId=CHAIN)
        require(all(decimal(tx[k]) == v for k, v in expected.items()), "Unexpected chain, nonce, fee or value")
        require(tx.get("signer", tx.get("from", "")).lower() == self.args.deployer
                and tx["to"].lower() == self.safe and data_hash(tx["input"]) == step["inputSha256"]
                and not tx.get("accessList"), "Unexpected payer, Safe or calldata")

    def verify_action(self, step):
        call = self.call(step["action"], step["safeNonce"])
        txid = step["tx"]
        require(call.digest == step["digest"], "Journal digest mismatch")
        receipt = self.rpc("eth_getTransactionReceipt", txid)
        require(receipt and decimal(receipt["status"]) == 1 and receipt["transactionHash"].lower() == txid
                and receipt["from"].lower() == self.args.deployer and receipt["to"].lower() == self.safe,
                "No successful matching Safe receipt. Recheck finality. Do not resend.")
        block = self.rpc("eth_getBlockByNumber", receipt["blockNumber"], False)
        require(decimal(receipt["blockNumber"]) <= self.height and receipt["blockHash"] == block["hash"],
                "Safe transaction is not finalized")
        tx = self.rpc("eth_getTransactionByHash", txid)
        self.check_outer(step, tx)
        require(tx["hash"].lower() == txid and tx["blockHash"] == block["hash"], "Mismatched Safe transaction")
        payload = tx["input"].lower()
        sigs = payload[-320:-60]  # 130 bytes and 30 bytes of ABI padding
        require(call.execute(sigs) == payload, "Unexpected Safe execution")
        events = [log for log in receipt["logs"] if log["address"].lower() == self.safe and log["topics"]
                  and log["topics"][0].lower() in (SUCCESS, FAILURE)]
        require(len(events) == 1 and not events[0].get("removed")
                and [v.lower() for v in events[0]["topics"]] == [SUCCESS, call.digest]
                and events[0]["data"].lower() == "0x" + word(0), "Missing successful zero-refund Safe execution")
        print("Verified Safe", step["action"], txid, "block", decimal(receipt["blockNumber"]))
        return decimal(block["timestamp"])

    def review(self):
        nonce = self.verify_safe()
        started = None
        for item in self.actions:
            timestamp = self.verify_action(item)
            if item["action"] == "activate":
                started = timestamp
        if self.actions:
            require(nonce == self.actions[-1]["safeNonce"] + 1, "Unexpected intervening Safe action")
        for step in self.steps:
            self.verify(step, registrar=self.market if self.actions else None, started=started)
        print("Registrar", self.market if self.actions else "unset",
              "priority", (f"{started} through {started + 90 * 86400} (exclusive)" if started else "disabled"))
        return nonce

    def simulate(self, payload, gas):
        tx = {"from": self.args.deployer, "to": self.safe, "value": "0x0", "data": payload, "gas": hex(gas)}
        for block in (self.at, "latest"):
            require(self.rpc("eth_call", tx, block).lower() == "0x" + word(1), "Safe execution simulation failed")
        return tx

    def plan(self, call, payload):
        tx = self.simulate(payload, self.args.max_gas)
        estimate = decimal(self.rpc("eth_estimateGas", tx))
        gas = (estimate * 115 + 99) // 100
        require(0 < gas <= self.args.max_gas, "Safe execution exceeds gas cap")
        base = decimal(self.rpc("eth_getBlockByNumber", "latest", False)["baseFeePerGas"])
        tip = decimal(self.rpc("eth_maxPriorityFeePerGas"))
        cap = self.args.max_fee_gwei * GWEI
        require(0 < base and 0 <= tip and base + tip <= cap, "Network fees exceed configured limit")
        fee = min(2 * base + tip, cap)
        require(decimal(self.rpc("eth_getBalance", self.args.deployer, self.at)) >= fee * gas,
                "Insufficient finalized MON for maximum fee")
        return {"action": call.action, "digest": call.digest, "safeNonce": call.nonce,
                "nonce": self.nonce(), "gas": gas, "maxFeePerGas": fee, "maxPriorityFeePerGas": tip,
                "inputSha256": data_hash(payload)}

    def sign_payer(self, step, payload):
        require(input("Type SUBMIT to sign the payer transaction: ") == "SUBMIT", "Cancelled")
        raw = launch.cast("mktx", "--from", self.args.deployer, "--keystore", str(self.args.payer_keystore.resolve()),
                          "--chain", str(CHAIN), "--no-proxy", "--rpc-url", "http://127.0.0.1:0",
                          "--gas-limit", str(step["gas"]), "--gas-price", str(step["maxFeePerGas"]),
                          "--priority-gas-price", str(step["maxPriorityFeePerGas"]), "--nonce", str(step["nonce"]),
                          "--value", "0", self.safe, payload, terminal=True,
                          **launch.signing_retries(self.args))
        parsed = json.loads(launch.cast("decode-transaction", "--json", data=raw))
        tx = parsed.get("data", parsed)
        self.check_outer(step, tx)
        require(tx["hash"].lower() == keccak(raw), "Signed transaction hash mismatch")
        return tx["hash"].lower(), raw

    def run(self):
        args = self.args
        nonce = self.review()
        if args.action == "verify":
            return
        if any(item["action"] == args.action for item in self.actions):
            print("Already finalized. No further action.")
            return
        require(args.action == ACTIONS[len(self.actions)], "Verify registrar appointment before activation")
        call = self.call(args.action, nonce)
        print("Monad 143. Public roles", json.dumps(self.roles), "(treasury pays gas)")
        print("Safe CALL", call.target, "data", "0x" + call.data, "value and refund 0")
        print("Action", args.action, "Safe nonce", nonce, "EIP-712 hash", call.digest)
        print("Maximum payer fee in wei", args.max_gas * args.max_fee_gwei * GWEI)
        if args.action == "activate":
            print("Activating starts the one-time 90-day priority clock immediately upon inclusion.")
        require(self.rpc("eth_call", {"from": self.safe, "to": call.target, "data": "0x" + call.data},
                         self.at) == "0x", "Target call reverted")
        if not args.broadcast:
            print("Read only. No signatures or transactions requested.")
            return
        check_keys(args, self.path)
        print("Two owner signatures authorize execution. The RPC sees them during simulation.")
        expected = "AUTHORIZE " + args.action.upper()
        require(input(f"Type {expected} to continue: ") == expected, "Cancelled")
        payload = call.execute(owner_signatures(args, call.digest))
        step = self.plan(call, payload)
        print("Payer transaction", json.dumps(step), "maximum fee in wei", step["gas"] * step["maxFeePerGas"])
        txid, raw = self.sign_payer(step, payload)
        require(self.review() == nonce and self.nonce() == step["nonce"], "Safe or payer nonce changed")
        self.simulate(payload, step["gas"])
        step["tx"] = txid
        self.actions.append(step)
        launch.save(self.path, self.actions)
        print("Transaction hash", txid, flush=True)
        require(self.rpc("eth_sendRawTransaction", raw).lower() == txid, "RPC hash mismatch. Do not resend.")
        for _ in range(45):
            receipt = self.rpc("eth_getTransactionReceipt", txid)
            if receipt and decimal(self.rpc("eth_getBlockByNumber", "finalized", False)["number"]) >= decimal(receipt["blockNumber"]):
                self.review()
                return
            time.sleep(2)
        raise RuntimeError("Finality pending. Use verify with the same journal. Do not resend.")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("action", choices=[*ACTIONS, "verify"])
    p.add_argument("--rpc", required=True)
    p.add_argument("--state", type=Path, required=True, help="Completed public deployment journal")
    p.add_argument("--members", type=address, nargs=3, required=True, help="All public owner addresses")
    p.add_argument("--deployer", type=address, required=True)
    p.add_argument("--max-gas", type=int, default=500_000)
    p.add_argument("--max-fee-gwei", type=int, default=200)
    p.add_argument("--broadcast", action="store_true")
    p.add_argument("--signer", type=address, action="append", default=[])
    p.add_argument("--owner-keystore", type=Path, action="append", default=[])
    p.add_argument("--payer-keystore", type=Path)
    args = p.parse_args()
    require(0 < args.max_gas <= 1_000_000 and 0 < args.max_fee_gwei <= 500, "Invalid gas or fee cap")
    require(not args.broadcast or args.action != "verify", "Verify is read-only")
    require(args.broadcast or not (args.signer or args.owner_keystore or args.payer_keystore),
            "Keystore arguments require --broadcast")
    rpc = launch.Rpc(args.rpc)
    builds = launch.artifacts()
    if args.broadcast:
        with open(str(args.state) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            Safe(args, builds, rpc).run()
    else:
        Safe(args, builds, rpc).run()


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
    except (Exception, KeyboardInterrupt):
        sys.exit("Stopped. Recheck both public journals and finality before any further action.")

#!/usr/bin/env python3
"""Read-only mainnet checks and one unsigned Safe CALL for the Stardust pilot."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
import json
import re
import sys
import time

from mainnet_collectibles import ROOT, Rpc as BaseRpc, USDC, address, cast, data_hash, decimal, require, word
import mainnet_safe as multisig
from stardust_plan import SAFE, OWNERS, TREASURY, PAYER

RPCS = ("https://rpc.monad.xyz", "https://rpc3.monad.xyz")
TOKEN = "0x6dea2dbd05c2d5d535c861decc7d3c13263f93fd"
BRIDGE = "0x211f5e951216646ff25ab48e36a873085b2863ee"
MANIFEST = json.loads((ROOT / "deployments/stardust-mainnet.json").read_text())
SALE = "0x692b0ff75a7583e01c758421850aa4f7e9583d5b"
SALE_RUNTIME = "0x0f64201c247c3baecd7329ecf6c052ade3e738fe61bfd7d0eba63515c3dc2229"
PILOT_ID = "0xb1d50e672f969df7a38c1ab5942fc979f2d3c9a5569942fa451e1659f22dbd77"
UNIT = 10**18
AMOUNT = 50_000 * UNIT
REWARDS = 500_000 * UNIT
INCREASED = REWARDS + AMOUNT
DELAY, WINDOW = 7 * 86400, 30 * 86400
ACTIONS = ("propose", "accept", "approve", "deposit", "activate", "restore")
SALE_ACTIONS = ("approve", "deposit", "activate")


class Rpc(BaseRpc):
    def __call__(self, method, *args):
        require(method in {"eth_chainId", "eth_getBlockByNumber", "eth_getCode", "eth_getStorageAt",
                           "eth_call", "eth_getTransactionReceipt"}, "Read-only pilot RPC")
        for wait in (1, 2, 4, None):
            try:
                return super().__call__(method, *args)
            except (OSError, RuntimeError) as err:
                if wait is None or (isinstance(err, RuntimeError) and "RPC failed on" not in str(err)):
                    raise
                time.sleep(wait)


def month(timestamp):
    date = datetime.fromtimestamp(timestamp, timezone.utc)
    return date.year * 100 + date.month


@lru_cache(None)
def selector(signature):
    return cast("sig", signature)[2:]


def encode(action, sale=None, approval_month=None):
    """There is no generic target/calldata or payment option."""
    if action in ("propose", "restore"):
        limit = INCREASED if action == "propose" else REWARDS
        return BRIDGE, "0xc4590d3f" + word(AMOUNT) + word(limit)
    if action == "accept":
        return BRIDGE, "0x13e42fdf"
    require(action in SALE_ACTIONS and sale, "Expected a verified sale")
    sale = address(sale)
    require(sale == SALE, "Unexpected sale address")
    if action == "approve":
        require(type(approval_month) is int and 202612 <= approval_month <= 999912
                and 1 <= approval_month % 100 <= 12, "Invalid approval month")
        return sale, "0x224b670e" + word(approval_month)
    if action == "deposit":
        return TOKEN, "0xa9059cbb" + word(sale) + word(AMOUNT)
    return sale, "0x3f4ba83a"


class PilotCall(multisig.Call):
    """Build only one of the constrained calls. Network preflight is separate."""
    def __init__(self, action, target, data, nonce):
        target = address(target)
        require(type(nonce) is int and 0 <= nonce < 2**64 and
                re.fullmatch("0x[0-9a-f]{8}([0-9a-f]{64}){0,2}", data), "Invalid nonce or payload")
        sale = "0x" + data[34:74] if action == "deposit" else target
        approval = decimal(data[10:]) if action == "approve" and len(data) == 74 else None
        require((target, data) == encode(action, sale, approval), "Unexpected Safe target or data")
        self.action, self.nonce, self.target, self.data = action, nonce, target, data[2:]
        args = word(target) + word(0)
        fields = args + multisig.keccak(data)[2:] + word(0) * 6 + word(nonce)
        digest = multisig.keccak("0x" + multisig.TX_TYPE + fields)
        self.digest = multisig.keccak("0x1901" + multisig.domain(SAFE)[2:] + digest[2:])
        self.head = args + word(320) + word(0) * 6
        self.tail = multisig.blob(self.data)


def call(action, target, data, nonce):
    return PilotCall(action, target, data, nonce)


def both(rpcs, query):
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(query, rpcs)
    require(a == b, "The two public providers disagree")
    return a


def _head(rpcs):
    def finalized(rpc):
        require(rpc("eth_chainId") == "0x8f", "Expected Monad chain ID 143")
        return decimal(rpc("eth_getBlockByNumber", "finalized", False)["number"])

    with ThreadPoolExecutor(2) as pool:
        height = min(pool.map(finalized, rpcs))

    def check(rpc):
        block = rpc("eth_getBlockByNumber", hex(height), False)
        ts = decimal(block["timestamp"])
        require(decimal(block["number"]) == height and -5 <= time.time() - ts <= 90,
                "Stale or inconsistent finalized block")
        return dict(block=height, timestamp=ts, blockHash=block["hash"])

    return both(rpcs, check)


class Snapshot:
    # Reuse the proxy, guard, module, handler, singleton and domain checks of
    # mainnet_safe while all reads use one common finalized block hash.
    safe = SAFE

    def __init__(self, rpc, head):
        self.rpc = rpc
        self.at = {"blockHash": head["blockHash"], "requireCanonical": True}

    def read(self, to, data):
        return self.rpc("eth_call", {"to": to, "data": "0x" + data}, self.at).lower()

    def network(self):
        require(decimal(self.read(SAFE, "e75235b8")) == 2, "Expected 2-of-3 Safe")
        raw = self.read(SAFE, "a0e67e2b")
        require(len(raw) == 322 and raw.startswith("0x" + word(32) + word(3)), "Wrong owner count")
        self.owners = sorted(address("0x" + raw[i+24:i+64]) for i in range(130, 322, 64))
        require(multisig.keccak("0x" + "".join(a[2:] for a in self.owners)) == OWNERS,
                "Owner roster differs from the original deployment")

    def state(self, sale, runtime):
        m = MANIFEST
        require(m["chain"] == 143 and address(m["owner"]) == SAFE and
                address(m["token"]["address"]) == TOKEN and address(m["bridge"]["address"]) == BRIDGE and
                address(m["payer"]) == PAYER and address(m["deployer"]) == TREASURY,
                "Unexpected deployment manifest")
        for target, name in [(TOKEN, "StardustMainnet"), (BRIDGE, "StardustBridgeV2")]:
            require(data_hash(self.rpc("eth_getCode", target, self.at)) ==
                    m["transactions"][name]["runtimeSha256"], f"Wrong {name} runtime")
        guardian, signer = address(m["guardian"]), address(m["voucherSigner"])
        common = dict(owner=SAFE, guardian=guardian, pendingOwner=0, paused=0)
        fixed = {
            TOKEN: dict(**common, minter=BRIDGE, spender=PAYER, pendingMinter=0, pendingSpender=0,
                        cap=1_000_000_000 * UNIT, decimals=18),
            BRIDGE: dict(**common, token=TOKEN, signer=signer, pendingSigner=0, ROLE_DELAY=DELAY,
                         ROLE_WINDOW=WINDOW, maxPerClaim=AMOUNT, hardDailyCap=5_000_000 * UNIT),
            USDC: dict(decimals=6),
        }
        queries = {
            "totalSupply": (TOKEN, "totalSupply()"),
            "safeBalance": (TOKEN, "balanceOf(address)", SAFE),
            "pilotStatus": (BRIDGE, "statusOf(bytes32)", PILOT_ID),
        }
        for k in ("dailyMintCap", "pendingMaxPerClaim", "pendingDailyMintCap", "pendingLimitsAt", "mintable"):
            queries[k] = (BRIDGE, k + "()")
        if sale:
            require(runtime == SALE_RUNTIME and
                    multisig.keccak(self.rpc("eth_getCode", sale, self.at)) == runtime, "Wrong sale runtime")
            fixed[sale] = dict(token=TOKEN, usdc=USDC, treasury=TREASURY, dailyLimit=2_000_000 * UNIT,
                               rate=2000, pendingRate=0, pendingRateAt=0, PILOT_AMOUNT=AMOUNT, PILOT_ID=PILOT_ID)
            for k in ("pilotMonth", "pilotRecipient", "pilotRemaining", "activated", "paused"):
                queries[k] = (sale, k + "()")
            queries["saleBalance"] = (TOKEN, "balanceOf(address)", sale)
        checks = {}
        for to, fields in fixed.items():
            for field, value in fields.items():
                key = to + "." + field
                queries[key] = (to, field + "()")
                checks[key] = value

        def fetch(item):
            name, (to, signature, *args) = item
            data = selector(signature) + "".join(word(arg) for arg in args)
            result = self.read(to, data)
            require(re.fullmatch("0x[0-9a-f]{64}", result), "Invalid result for " + name)
            if name in checks:
                require(result == "0x" + word(checks[name]), "Unexpected " + name)
            return name, decimal(result)

        with ThreadPoolExecutor(2) as pool:
            result = dict(pool.map(fetch, queries.items()))
        state = {k: v for k, v in result.items() if k not in checks}
        state.update(safe=SAFE, nonce=multisig.Safe.verify_safe(self), owners=self.owners)
        return state


def inspect(sale=None, runtime=None):
    require((sale is None) == (runtime is None), "Supply both sale address and expected runtime")
    if sale is not None:
        sale = address(sale)
        require(sale == SALE and runtime == SALE_RUNTIME, "Expected independently reviewed sale and runtime")
    rpcs = [Rpc(url) for url in RPCS]
    head = _head(rpcs)
    info = both(rpcs, lambda rpc: Snapshot(rpc, head).state(sale, runtime))
    return dict(**head, **info, sale=sale, runtime=runtime)


def _plan(action, state):
    cap = state["dailyMintCap"]
    pending = state["pendingLimitsAt"]
    expected = state["pendingMaxPerClaim"] == AMOUNT and state["pendingDailyMintCap"] == INCREASED
    clear = pending == state["pendingMaxPerClaim"] == state["pendingDailyMintCap"] == 0
    status = state["pilotStatus"]
    now = state["timestamp"]
    if action == "propose":
        require(clear and cap == REWARDS and status == 0, "Cap changed, pending proposal or pilot ID consumed")
        require(state["totalSupply"] + INCREASED <= 1_000_000_000 * UNIT, "Insufficient supply headroom")
    elif action == "accept":
        require(cap == REWARDS and expected and pending and status == 0, "Proposal missing or different")
        require(pending <= now <= pending + WINDOW, "Seven-day delay still active or acceptance window elapsed")
    elif action == "restore":
        require((cap == REWARDS and expected and pending) or (cap == INCREASED and clear and status == 1),
                "No matching proposal to cancel or finalized pilot to close")
    else:
        require(action in SALE_ACTIONS and state["sale"] and state["runtime"] == SALE_RUNTIME,
                "Supply the independently verified paused sale")
        require(state["paused"] == 1 and state["activated"] == 0 and clear, "Not a paused, unlaunched sale")
        require(cap == REWARDS, "Expected the unchanged 500,000 SDUST shared bridge limit")
        if action == "approve":
            require(status == 0 and state["pilotMonth"] < month(now)
                    and state["saleBalance"] == 0, "Unexpected approval, balance or bridge state")
            # This one-time allocation uses the existing full bucket. The relay
            # must separately settle pending rewards first and recheck at issue.
            require(state["mintable"] == REWARDS, "Wait for the existing bridge budget to refill")
            require(state["totalSupply"] + REWARDS <= 1_000_000_000 * UNIT, "Insufficient supply headroom")
            expected = (decimal(SAFE), AMOUNT) if state["pilotMonth"] else (0, 0)
            require((state["pilotRecipient"], state["pilotRemaining"]) == expected,
                    "Unexpected existing pilot recipient or amount")
        else:
            require(status == 1 and 202612 <= state["pilotMonth"] <= month(now) and
                    state["pilotRecipient"] == decimal(SAFE) and state["pilotRemaining"] == AMOUNT,
                    "Unverified pilot funding, month, recipient or remaining inventory")
            if action == "deposit":
                require(state["saleBalance"] == 0 and state["safeBalance"] >= AMOUNT,
                        "Deposit requires an empty sale and issued Safe funds")
            else:
                require(state["saleBalance"] == AMOUNT, "Expected exactly 50,000 SDUST in the sale")
    target, data = encode(action, state.get("sale"), month(now))
    return call(action, target, data, state["nonce"])


def prepare(action, sale=None, runtime=None, claim=None, deposit=None):
    # Keep the original proposal decodable for journal and historical review.
    # No new budget increase or acceptance is part of this pilot.
    require(action not in ("propose", "accept"), "Increase retired. Use status to audit the previous proposal.")
    state = inspect(sale, runtime)
    item = _plan(action, state)
    rpcs = [Rpc(url) for url in RPCS]
    if action in ("deposit", "activate"):
        _evidence(rpcs, state, claim, deposit, action)

    def simulate(rpc):
        reader = Snapshot(rpc, state)
        require(reader.read(SAFE, item.getter()) == item.digest, "Safe digest mismatch")
        out = rpc("eth_call", {"from": SAFE, "to": item.target, "data": "0x" + item.data}, reader.at)
        require(out == ("0x" + word(1) if action == "deposit" else "0x"), "Simulation did not succeed")
        return True

    both(rpcs, simulate)
    require(-5 <= time.time() - state["timestamp"] <= 90, "Preflight expired. Run again.")
    return dict(**state, action=action, target=item.target, data="0x" + item.data, value=0, digest=item.digest)


CLAIMED = "0x0508a8b4117d9a7b3d8f5895f6413e61b4f9a2df35afbfb41e78d0ecfff1843f"
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def _receipt(rpc, state, tx, funding):
    require(isinstance(tx, str) and re.fullmatch("0x[0-9a-fA-F]{64}", tx),
            "Expected finalized claim and, for activation, deposit transaction hashes")
    tx = tx.lower()
    result = rpc("eth_getTransactionReceipt", tx)
    require(result and result["transactionHash"].lower() == tx and result["status"] == "0x1"
            and result["to"].lower() == (BRIDGE if funding else SAFE), "Incorrect or unsuccessful receipt")
    block = rpc("eth_getBlockByNumber", result["blockNumber"], False)
    height = decimal(result["blockNumber"])
    require(height <= state["block"] and block["number"] == result["blockNumber"]
            and block["hash"] == result["blockHash"], "Receipt missing from finalized chain")
    if funding:
        require(month(decimal(block["timestamp"])) == state["pilotMonth"],
                "Pilot was issued outside the approved month")
    seen = []
    for log in result["logs"]:
        emitter = log["address"].lower()
        if emitter not in (BRIDGE, TOKEN):
            continue
        require(not log.get("removed") and log["transactionHash"].lower() == tx
                and log["blockHash"] == block["hash"], "Inconsistent receipt log")
        seen.append((emitter, [t.lower() for t in log["topics"]], log["data"].lower()))
    amount, owner = "0x" + word(AMOUNT), "0x" + word(SAFE)
    if funding:
        expected = [(BRIDGE, [CLAIMED, PILOT_ID, owner], amount),
                    (TOKEN, [TRANSFER, "0x" + word(0), owner], amount)]
    else:
        expected = [(TOKEN, [TRANSFER, owner, "0x" + word(SALE)], amount)]
    require(seen == expected, "Expected only the exact pilot events and amount")
    return height, decimal(result["transactionIndex"]), block["hash"]


def _evidence(rpcs, state, claim, deposit, action):
    issued = both(rpcs, lambda rpc: _receipt(rpc, state, claim, True))
    if action == "activate":
        funded = both(rpcs, lambda rpc: _receipt(rpc, state, deposit, False))
        require(funded[:2] > issued[:2], "The deposit must follow the mint")


def _serialize(value):
    # Safe Transaction Builder's checksum sorts object keys and excludes meta.name.
    # See https://github.com/safe-global/safe-wallet-monorepo/blob/dev/apps/tx-builder/src/lib/checksum.ts
    if isinstance(value, list):
        return "[" + ",".join(map(_serialize, value)) + "]"
    if isinstance(value, dict):
        keys = sorted(value)
        return "{" + _serialize(keys) + "".join(_serialize(value[k]) + "," for k in keys) + "}"
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def builder(item):
    """Export exactly one zero-value Safe call from a freshly simulated plan."""
    checked = _plan(item["action"], item)
    require((item["safe"], item["value"], item["target"], item["data"], item["digest"]) ==
            (SAFE, 0, checked.target, "0x" + checked.data, checked.digest), "Changed plan")
    meta = dict(name=None, createdFromSafeAddress=SAFE,
                description=f"Review one direct CALL on Monad, Safe nonce {checked.nonce}, "
                            f"expected Safe hash {checked.digest}. Recheck on-chain state before signing.")
    tx = dict(to=checked.target, value="0", data="0x" + checked.data)
    out = dict(version="1.0", chainId="143", createdAt=item["timestamp"] * 1000,
               meta=meta, transactions=[tx])
    meta["checksum"] = multisig.keccak("0x" + _serialize(out).encode().hex())
    meta["name"] = "Uplink Stardust pilot - " + item["action"]
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status",) + ACTIONS)
    parser.add_argument("--sale", action="store_true", help="also check the pinned, deployed sale")
    parser.add_argument("--claim", help="finalized pilot bridge claim transaction hash")
    parser.add_argument("--deposit", help="finalized Safe deposit transaction hash")
    parser.add_argument("--builder", action="store_true", help="export one unsigned review file as JSON")
    args = parser.parse_args()
    try:
        sale = (SALE, SALE_RUNTIME) if args.sale or args.action in SALE_ACTIONS else (None, None)
        if args.action == "status":
            require(not args.builder, "Status has no transaction")
            item = inspect(*sale)
        else:
            item = prepare(args.action, *sale, claim=args.claim, deposit=args.deposit)
        if args.builder:
            result = builder(item)
        else:
            def iso(ts):
                return datetime.fromtimestamp(ts, timezone.utc).isoformat()
            result = {k: str(v) if isinstance(v, int) and v >= 2**53 else v for k, v in item.items()}
            result["observedUTC"] = iso(item["timestamp"])
            if item["pendingLimitsAt"]:
                result["acceptFromUTC"] = iso(item["pendingLimitsAt"])
                result["acceptThroughUTC"] = iso(item["pendingLimitsAt"] + WINDOW)
        print(json.dumps(result, indent=2))
    except (RuntimeError, KeyError, TypeError, ValueError, OSError, argparse.ArgumentTypeError) as err:
        print("Stopped without signing or sending.", err, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

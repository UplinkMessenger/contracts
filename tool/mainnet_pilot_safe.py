#!/usr/bin/env python3
"""Review one constrained Uplink pilot action. Only --interactive in Terminal can request signatures."""
import argparse
import fcntl
import json
from pathlib import Path
import sys
import time

import mainnet_collectibles as base
import mainnet_safe as multisig
import mainnet_stardust_sale as sale
import stardust_pilot as pilot
import stardust_reserve_plan as reserve
import stardust_switch as switch
from mainnet_batch import together
from mainnet_collectibles import decimal, require
from stardust_plan import SAFE, TREASURY

PROPOSAL = "0xef32e9730f5690526742b41a0e8401c8d89c2cb67e11318ae597a695c6290e83"
STEPS = {
    "switch": "Propose the verified 6.5M replacement as token minter. Starts a SEVEN DAY wait. No mint.",
    "clear": "Cancel the outgoing bridge 650k proposal. Keep the outgoing 50k/500k limits until handoff.",
    "reserve": "Propose 650,000 SDUST per day, 50,000 per claim unchanged. Starts 7-day wait. No issuance.",
    "propose": "Start 7-day delay. Max claim unchanged at 50,000 SDUST. Daily refill 500,000 -> 550,000.",
    "accept": "Apply the matured 550,000/day limit. The existing budget will refill gradually.",
    "approve": "Approve ONE 50,000 SDUST allocation to the Safe for this UTC month. No mint here.",
    "deposit": "Transfer exactly 50,000 existing SDUST from the Safe into the verified paused sale.",
    "activate": "Open the 2,000 SDUST/USDC sale to everyone, lifetime limit 50,000 SDUST.",
    "restore": "Restore the 500,000 SDUST daily refill or cancel the matching pending increase.",
}
MAX_GAS = 400_000
MAX_FEE_GWEI = 120


def checked_call(plan):
    require(plan["safe"] == SAFE and plan["value"] == 0 and plan["action"] in STEPS,
            "Expected a direct zero-value pilot action")
    if plan["action"] in ("switch", "clear"):
        call = switch.SwitchCall(plan["action"], plan["nonce"])
        require(plan["target"] == call.target and plan["data"] == "0x" + call.data, "Unexpected switch")
    elif plan["action"] == "reserve":
        call = reserve.ReserveCall(plan["nonce"])
        require(plan["target"] == call.target and plan["data"] == "0x" + call.data,
                "Unexpected reserve proposal")
    else:
        call = pilot.call(plan["action"], plan["target"], plan["data"], plan["nonce"])
    require(call.digest == plan["digest"], "Unexpected Safe hash")
    if call.action == "propose":
        require(call.nonce == 5 and call.digest == PROPOSAL, "First proposal changed. Review before signing")
    return call


class Node(multisig.Safe):
    def __init__(self, launch, rpc, expected):
        args = argparse.Namespace(state=launch, members=json.loads(launch.read_text())["members"],
                                  deployer=TREASURY, signing_attempts=3, max_gas=MAX_GAS, max_fee_gwei=MAX_FEE_GWEI)
        super().__init__(args, {}, rpc)
        require(self.safe == SAFE, "Wrong Safe")
        self.expected = expected

    def call(self, action, nonce):
        c = self.expected
        require(c.action == action and c.nonce == nonce
                and self.read(SAFE, c.getter()) == c.digest, "Safe proposal mismatch")
        return c

    def quote(self, payload):
        nonce = self.verify_safe()
        return self.plan(self.call(self.expected.action, nonce), payload)

    def finalized(self, step):
        self.network()
        receipt = self.rpc("eth_getTransactionReceipt", step["tx"])
        if not receipt or decimal(receipt["blockNumber"]) > self.height:
            return None
        timestamp = self.verify_action(step)
        gas, price = decimal(receipt["gasUsed"]), decimal(receipt["effectiveGasPrice"])
        require(0 < gas <= step["gas"] <= MAX_GAS and 0 < price <= step["maxFeePerGas"] <= MAX_FEE_GWEI * base.GWEI,
                "Unexpected gas or payment")
        return dict(step, block=decimal(receipt["blockNumber"]), blockHash=receipt["blockHash"],
                    timestamp=timestamp, paidWei=str(gas * price))


def owners(args, folder, indices, journal):
    require(len(set(indices)) == 2 and set(indices) <= {1, 2, 3}, "Two different owner numbers required")
    roots = [folder / "signers" / f"Signer-{i}" for i in indices]
    args.signer = [base.address((root / "address.txt").read_text().strip()) for root in roots]
    args.owner_keystore = [root / "key" for root in roots]
    args.payer_keystore = folder / "deployer"
    require(all(not p.is_symlink() for p in args.owner_keystore + [args.payer_keystore]), "Unexpected key link")
    multisig.check_keys(args, journal)


def review(action, claim, deposit):
    require(pilot.SALE == sale.TARGET and pilot.SALE_RUNTIME == sale.RUNTIME, "Different sale pins")
    if action in ("switch", "clear"):
        plan = switch.current(action)
    elif action == "reserve":
        checked = reserve.review()
        plan = dict(action=action, safe=SAFE, value=0, nonce=checked["nonce"], target=checked["to"],
                    data=checked["data"], digest=checked["digest"])
    else:
        plan = pilot.prepare(action, sale.TARGET, sale.RUNTIME, claim=claim, deposit=deposit)
    c = checked_call(plan)
    return dict(action=action, safe=SAFE, target=c.target, data=plan["data"], nonce=c.nonce,
                digest=c.digest, value=0)


def run(options):
    action, launch = options.action, options.launch
    folder = launch.parent
    path = folder / ("stardust-pilot-" + action + "-143.json")
    require(not path.is_symlink() and not launch.is_symlink(), "Unexpected journal link")
    # Never sign a second time after a lost RPC reply. Check the exact saved digest and receipt.
    saved = json.loads(path.read_text()) if path.exists() else None
    def prepare():
        return review(action, options.claim, options.deposit)
    plan = saved["plan"] if saved is not None else prepare()
    require(plan["action"] == action, "Wrong action in journal")
    c = checked_call(plan)
    nodes = [Node(launch, sale.Rpc(url), c) for url in sale.ENDPOINTS]
    def confirm(step):
        result = together(nodes, lambda n: n.finalized(step))
        if result is None:
            return False
        base.save(path, result)
        print("Verified", action, result["tx"], "block", result["block"], "cost", result["paidWei"], "wei")
        if action in ("propose", "reserve", "switch"):
            at = result["timestamp"] + pilot.DELAY
            print("Earliest acceptance", time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(at)))
        return True

    if saved is not None:
        require(confirm(saved), "Not finalized yet. Recheck this journal. Do not resend.")
        return
    print("Monad 143 | Safe", SAFE, "| nonce", c.nonce)
    print(STEPS[action])
    if action == "approve":
        print("Approval month (UTC)", decimal(plan["data"][10:]))
    print("Direct CALL", c.target, "| zero MON | no refund or delegation")
    print("Calldata", plan["data"])
    print("Safe hash", c.digest, flush=True)
    if not options.interactive:
        print("Read only. No signature or transaction.")
        return
    args = nodes[0].args
    owners(args, folder, options.owners, path)
    print("Signers in order", *args.signer)
    print("Both signatures authorize execution. The signed call is simulated on both public providers.")
    print("Payer", TREASURY, "absolute maximum gas cost", MAX_GAS * MAX_FEE_GWEI / 1e9, "MON")
    require(input(f"Type {action.upper()} to authorize this Safe action: ") == action.upper(), "Cancelled")
    signatures = multisig.owner_signatures(args, c.digest)
    payload = c.execute(signatures)
    require(prepare() == plan, "State changed. No execution submitted")
    step = together(nodes, lambda n: n.quote(payload))
    print("Maximum network cost", step["gas"] * step["maxFeePerGas"] / 1e18, "MON")
    txid, raw = nodes[0].sign_payer(step, payload)
    require(txid == multisig.keccak(raw) and together(nodes, lambda n: n.quote(payload)) == step
            and not path.exists() and not path.is_symlink(), "Safe or fee terms changed")
    record = dict(step, tx=txid, plan=plan)
    base.save(path, record)
    print("Transaction", txid, flush=True)
    require(nodes[0].rpc("eth_sendRawTransaction", raw).lower() == txid, "Hash mismatch. Do not resend")
    for _ in range(45):
        time.sleep(2)
        if all(n.rpc("eth_getTransactionReceipt", txid) for n in nodes) and confirm(record):
            return
    raise RuntimeError("Check finality with the same command. No second submission.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("action", choices=tuple(STEPS))
    p.add_argument("--launch", type=Path, default=sale.LAUNCH)
    p.add_argument("--claim", help="Final claim hash for deposit or activation")
    p.add_argument("--deposit", help="Final deposit execution hash for activation")
    p.add_argument("--owners", type=int, choices=(1, 2, 3), nargs=2, default=(1, 2))
    p.add_argument("--interactive", action="store_true")
    opts = p.parse_args()
    try:
        with open(str(opts.launch) + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run(opts)
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit(f"Stopped ({type(exc).__name__}). Check the journal before any further action.")

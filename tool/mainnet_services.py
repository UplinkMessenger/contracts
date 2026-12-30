"""Fixed Monad mainnet deployments. Read-only unless run interactively with --broadcast."""
import argparse
import fcntl
import json
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import time

from mainnet_collectibles import ROOT, ENV, Rpc, address, cast, check_runtime, data_hash, decimal, require, save, word
import relay_proofs_plan as proofs
from stardust_launch import DEPLOYER, SAFE, PAYER, NETWORKS, Live, GAS_CAP, both
from mainnet_safe import keccak

TOKEN = "0x6dea2dbd05c2d5d535c861decc7d3c13263f93fd"
SOURCE = "0xd6748b835132fb58c0cbf7f154bb92f930cd35af"
MEMBERS = ["0x4da0e2113680004e1e2589eaa4fd0fb4e7105b14", "0xcf7925847590b58331147569b6c1d703edfdaf95"]
SOURCE_HASH = "0x657e8875c156aeae35fbd679b210db84ebe478d864577c188da893fdbe711c29"
START = 9
SPECS = [
    ("TeamUplinkMainnet", "0x5fc4b51cc62a1dd3c6c9d3f69b1703bbf2be659f", 950000,
     "f0120d41ac5a056baf992707677e90ba46416c7a13149a81b170ab47de50f3df"),
    (proofs.NAME, "0x18528dedccb83e73a4019f89671904675cd14e78", 5500000, proofs.PIN),
    ("CirclePass", "0x3e0f20d250c43a0a513795d0e64e6d2a53060fba", 2600000,
     "4fdca0e5e781fac5758b238538f60c41bab70c39d235bc696b24bf6f1ab44d57"),
]


def admins(chain):
    return "0x" + "".join(map(word, [chain, 64, len(MEMBERS), *MEMBERS]))


def source(rpc):
    data = proofs.snapshot(rpc)
    require(rpc("eth_getBlockByNumber", hex(92499883), False)["hash"] == SOURCE_HASH, "Team snapshot changed")
    for at in (hex(92499883), "finalized"):
        require(rpc("eth_call", {"to": SOURCE, "data": "0xa5de3619"}, at).lower() == admins(10143), "Team changed")
    return data


def artifacts():
    builds = {}
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(["forge", "build", "--offline", "--no-cache", "--quiet", "--out", out] +
                       [f"src/{name}.sol" for name, *_ in SPECS], cwd=ROOT, env=ENV, check=True)
        for name, _, _, pin in SPECS:
            obj = json.loads((Path(out) / f"{name}.sol" / f"{name}.json").read_text())
            require(data_hash(obj["bytecode"]["object"]) == pin, "Unreviewed " + name)
            builds[name] = obj
    return builds


class Extension(Live):
    def init(self, name):
        obj = self.builds[name]
        if name == proofs.NAME:
            return proofs.init(obj, self.manifest)
        code = obj["bytecode"]["object"]
        if name == "CirclePass":
            code += cast("abi-encode", "f(address,address,address,uint16)", TOKEN, SAFE, DEPLOYER, "500")[2:]
        else:
            require(name == "TeamUplinkMainnet", "Unknown deployment")
        return code

    def proposal(self, i):
        name, target, limit, _ = SPECS[i]
        require(target == self.predict(START+i), "Wrong deployment address")
        require(self.rpc("eth_getCode", target, "latest") == "0x", "Address occupied")
        tx = {"from": DEPLOYER, "value": "0x0", "data": self.init(name)}
        gas = (decimal(self.rpc("eth_estimateGas", tx))*115+99)//100
        require(21000 < gas <= limit, "Unexpected gas estimate")
        runtime = self.rpc("eth_call", {**tx, "gas": hex(gas)}, self.at)
        check_runtime(self.builds[name], runtime)
        block = self.rpc("eth_getBlockByNumber", "latest", False)
        tip = decimal(self.rpc("eth_maxPriorityFeePerGas"))
        base = decimal(block["baseFeePerGas"])
        require(0 < base and 0 <= tip and base+tip <= GAS_CAP, "Fees too high")
        return dict(contract=name, address=target, nonce=START+i, gas=gas,
                    maxFeePerGas=min(GAS_CAP, 2*base+tip), maxPriorityFeePerGas=tip, runtimeSha256=data_hash(runtime))

    def verify_step(self, i, step):
        name, target, limit, _ = SPECS[i]
        require(step["contract"] == name and step["address"] == target == self.predict(START+i)
                and step["nonce"] == START+i and step["maxFeePerGas"] <= GAS_CAP and step["gas"] <= limit, "Journal mismatch")
        txid = step["tx"]
        receipt = self.rpc("eth_getTransactionReceipt", txid)
        require(receipt and decimal(receipt["status"]) == 1 and receipt["transactionHash"].lower() == txid
                and receipt["from"].lower() == DEPLOYER and receipt["contractAddress"].lower() == target,
                "Receipt pending or failed. Do not resend.")
        height = receipt["blockNumber"]
        require(decimal(height) <= self.height and receipt["blockHash"] ==
                self.rpc("eth_getBlockByNumber", height, False)["hash"], "Not finalized")
        tx = self.rpc("eth_getTransactionByHash", txid)
        self.check_tx(step, tx)
        require(tx["hash"].lower() == txid and tx["blockHash"] == receipt["blockHash"], "Unexpected deployment transaction")
        runtime = self.rpc("eth_getCode", target, self.at)
        obj = self.builds[name]
        check_runtime(obj, runtime)
        require(data_hash(runtime) == step["runtimeSha256"], "Deployment differs from simulation")
        fields = {"owner": SAFE, "pendingOwner": 0}
        if i == 0:
            require(self.read(target, "a5de3619") == admins(143), "Reviewer set changed")
            fields.update(SOURCE=SOURCE, SOURCE_BLOCK=92499883, SOURCE_HASH=SOURCE_HASH, SAFE=SAFE)
        elif i == 1:
            proofs.verify_contract(lambda selector: self.read(target, selector), obj, self.manifest)
        else:
            fields.update(token=TOKEN, treasury=DEPLOYER, feeBps=500, pendingFeeAt=0, pendingFeeBps=0,
                          NOTICE=604800, MAX_FEE_BPS=1000)
        for key, expected in fields.items():
            require(self.read(target, obj["methodIdentifiers"][key+"()"]) == "0x"+word(expected), "Unexpected "+key)
        return decimal(height)

    def verify(self):
        _, nonce = self.identify()
        steps = self.journal["steps"]
        require(nonce == START+len(steps), "Unexpected deployment nonce. Do not resend.")
        for method, expected in [("owner()", SAFE), ("spender()", PAYER), ("paused()", 0)]:
            require(self.read(TOKEN, cast("sig", method)[2:]) == "0x"+word(expected), "Stardust role changed")
        if len(steps) < 3:
            require(decimal(self.rpc("eth_getBlockByNumber", "finalized", False)["timestamp"])//86400 == proofs.START,
                    "Reconcile the UTC day before proceeding")
        return [self.verify_step(i, row) for i, row in enumerate(steps)]


def run(opt):
    directory = opt.wallets
    public = json.loads((directory/"safe-public.json").read_text())
    members = sorted(map(address, public["signers"]))
    require(len(set(members)) == 3 and address(public["safe"]) == SAFE and public["threshold"] == 2, "Unexpected Safe")
    args = SimpleNamespace(owner=SAFE, members=members, state=opt.state, keystore=directory/"deployer", deployer=DEPLOYER)
    builds = artifacts()
    data = proofs.both(source, proofs.SOURCES)
    require(json.loads(proofs.MANIFEST.read_text()) == data and proofs.commitment(data) == proofs.HASH, "Source records changed")
    print("Monad mainnet 143, gas only. Treasury and deployer", DEPLOYER, "owner", SAFE)
    print("Two reviewers, 20 watchers, 17 proof days, quorum 5, keeper", PAYER)
    print("CirclePass token", TOKEN, "fee 5% of sale price to treasury")
    state = {"chain": 143, "owner": SAFE, "deployer": DEPLOYER, "history": proofs.HASH}
    if args.state.exists():
        previous = json.loads(args.state.read_text())
        require(all(previous[k] == v for k, v in state.items()), "Different journal")
        state = previous
    steps = state.setdefault("steps", [])
    require(len(steps) <= len(SPECS), "Extra records")
    clients = [Extension(args, builds, data, Rpc(u), state) for u in NETWORKS]
    main = clients[0]
    while True:
        heights = both(lambda c: c.verify(), clients)
        i = len(steps)
        print("Verified creation receipts", heights, flush=True)
        if i == len(SPECS):
            state.update(blocks=heights, verified=True)
            if opt.broadcast:
                save(args.state, state)
            print("All three deployments verified.")
            return
        proposals = []
        for n in range(i, i+1 if opt.broadcast else len(SPECS)):
            proposal = main.proposal(n)
            other = clients[1].proposal(n)
            require(proposal["runtimeSha256"] == other["runtimeSha256"], "Simulated runtimes differ")
            proposal["gas"] = max(proposal["gas"], other["gas"])
            proposals.append(proposal)
            print(proposal["contract"], proposal["address"], "max gas fee",
                  proposal["gas"]*proposal["maxFeePerGas"]/10**18, "MON", flush=True)
        for c in clients:
            require(decimal(c.rpc("eth_getBalance", DEPLOYER, c.at)) >= sum(r[2] * GAS_CAP for r in SPECS[i:]),
                    "Insufficient deployment reserve")
        if not opt.broadcast:
            return
        step = proposals[0]
        txid, raw = main.sign(step)
        require(txid == keccak(raw), "Signed hash mismatch")
        require(both(lambda c: c.nonce(), clients) == step["nonce"], "Nonce changed")
        step["tx"] = txid
        steps.append(step)
        save(args.state, state)
        print("Recorded", txid, flush=True)
        require(main.rpc("eth_sendRawTransaction", raw).lower() == txid, "Unexpected hash. Do not resend.")
        for _ in range(45):
            if all((receipt := c.rpc("eth_getTransactionReceipt", txid)) and
                   decimal(c.rpc("eth_getBlockByNumber", "finalized", False)["number"]) >= decimal(receipt["blockNumber"])
                   for c in clients):
                break
            time.sleep(2)
        else:
            raise RuntimeError("Pending finality. Do not resend.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wallets", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--broadcast", action="store_true")
    options = parser.parse_args()
    os.umask(0o077)
    require(not options.state.is_symlink(), "Invalid journal")
    with Path(str(options.state)+".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(options)

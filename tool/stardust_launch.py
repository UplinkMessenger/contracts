"""Review a fixed Stardust migration. Broadcast only from a user-controlled Terminal."""
import argparse
import fcntl
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import mainnet_collectibles as deployment
import mainnet_safe as multisig
import stardust_plan as plan
from mainnet_collectibles import Rpc, require, word, cast, data_hash, decimal, address, save
from stardust_snapshot import snapshot, rpc_at, DEFAULT_RPC

GUARDIAN = "0x52f6207ef126f73cd4cd0d490d7413a99aff68a8"
ISSUER = "0x7bd313343ccab633634e8acee85a2763ebd031ad"
NAMES = tuple(plan.PINS)
ACTIONS = ("minter", "spender")
NETWORKS = ("https://rpc.monad.xyz", "https://rpc2.monad.xyz")
SOURCES = (DEFAULT_RPC, "https://rpc.ankr.com/monad_testnet")
DEPLOYER = plan.TREASURY
SAFE = plan.SAFE
PAYER = plan.PAYER
UNITS = 10**18
GAS_CAP = 200 * 10**9


def both(fn, clients):
    with ThreadPoolExecutor(2) as pool:
        left, right = pool.map(fn, clients)
    require(left == right, "Independent providers disagree")
    return left


class RoleCall(multisig.Call):
    """Only setMinter(verified bridge) or setSpender(dedicated payer) on the imported token."""
    def __init__(self, action, token, bridge, nonce):
        require(action in ACTIONS and token != bridge, "Unexpected operation")
        self.action, self.nonce, self.target = action, nonce, address(token)
        self.data = "fca3b5aa" + word(address(bridge)) if action == "minter" else "44439209" + word(PAYER)
        args = word(token) + word(0)
        fields = args + multisig.keccak("0x" + self.data)[2:] + word(0)*6 + word(nonce)
        self.digest = multisig.keccak("0x1901" + multisig.domain(SAFE)[2:] +
                                      multisig.keccak("0x" + multisig.TX_TYPE + fields)[2:])
        self.head = args + word(320) + word(0)*6
        self.tail = multisig.blob(self.data)


class Live(multisig.Safe):
    def __init__(self, args, builds, manifest, rpc, state):
        self.args, self.builds, self.rpc = args, builds, rpc
        self.safe, self.manifest, self.journal = SAFE, manifest, state
        self.state = {"members": sorted(args.members)}

    def network(self):
        # Also check that no modules, fallback, guard or implementation were changed.
        super().network()
        plan.verify_roles(self.rpc, GUARDIAN, ISSUER)
        for who, minimum in [(PAYER, 10**17), (GUARDIAN, 4 * 10**17), (ISSUER, 0)]:
            require(self.rpc("eth_getCode", who, self.at) == "0x", "Unexpected delegated account")
            require(decimal(self.rpc("eth_getBalance", who, self.at)) >= minimum, "Insufficient operational gas")

    def identify(self):
        safe_nonce = self.verify_safe()
        return safe_nonce, self.nonce()

    def setup(self):
        self.token,self.bridge = [self.predict(self.journal["nonce"] + i) for i in range(2)]
        require(all(a not in self.manifest["holders"] for a in (self.token,self.bridge)), "Contract address collision")
        self.params = plan.constructors(self.manifest, GUARDIAN, ISSUER, self.token)

    def init(self, name):
        return self.builds[name]["bytecode"]["object"] + self.params[NAMES.index(name)][2:]

    def call(self, action, nonce):
        c = RoleCall(action, self.token, self.bridge, nonce)
        require(self.read(SAFE,c.getter())==c.digest,"Safe digest mismatch")
        return c

    def proposal(self, i):
        name = NAMES[i]
        nonce = self.journal["nonce"] + i
        target = self.predict(nonce)
        require(self.rpc("eth_getCode",target,"latest")=="0x", "Deployment address occupied")
        tx = dict(value="0x0", data=self.init(name), nonce=hex(nonce))
        tx["from"] = DEPLOYER
        require(len(tx["data"])<=98306, "Constructor too large")
        estimate = decimal(self.rpc("eth_estimateGas",tx))
        gas = (estimate*115+99)//100
        require(21000 < gas <= (4_000_000 if i==0 else 2_500_000),"Gas estimate out of bounds")
        block = self.rpc("eth_getBlockByNumber","latest",False)
        base = decimal(block["baseFeePerGas"])
        tip = decimal(self.rpc("eth_maxPriorityFeePerGas"))
        require(0<base and 0<=tip and base+tip<=GAS_CAP, "Network too expensive")
        code = self.rpc("eth_call",{**tx,"gas":hex(gas)},self.at)
        deployment.check_runtime(self.builds[name],code)
        fee = min(GAS_CAP,2*base+tip)
        require(decimal(self.rpc("eth_getBalance",DEPLOYER,self.at))>=fee*gas,"Insufficient deployer funds")
        return dict(contract=name,address=target,nonce=nonce,gas=gas,maxFeePerGas=fee,
                    maxPriorityFeePerGas=tip,runtimeSha256=data_hash(code))

    def check_deployed(self, i, entry, count):
        target = [self.token,self.bridge][i]
        name = NAMES[i]
        require(entry["contract"]==name and entry["address"]==target,"Wrong creation order")
        receipt = self.rpc("eth_getTransactionReceipt",entry["tx"])
        require(receipt and decimal(receipt["status"])==1 and receipt["contractAddress"].lower()==target
                and receipt["from"].lower()==DEPLOYER and receipt["transactionHash"].lower()==entry["tx"],
                "Creation not confirmed. Do not resend.")
        number = receipt["blockNumber"]
        require(decimal(number)<=self.height and receipt["blockHash"]==self.rpc("eth_getBlockByNumber",number,False)["hash"],
                "Creation not final")
        tx=self.rpc("eth_getTransactionByHash",entry["tx"])
        self.check_tx(entry,tx)
        require(tx["hash"].lower()==entry["tx"] and tx["blockHash"]==receipt["blockHash"],"Wrong receipt")
        code=self.rpc("eth_getCode",target,self.at)
        deployment.check_runtime(self.builds[name],code)
        require(data_hash(code)==entry["runtimeSha256"],"Deployed runtime differs from simulation")
        fields = dict(owner=SAFE, guardian=GUARDIAN, pendingOwner=0, paused=0)
        if i==0:
            m=self.manifest
            fields.update(snapshotHash=m["snapshotHash"], snapshotBlock=m["block"], snapshotBlockHash=m["blockHash"],
                          snapshotSupply=int(m["supply"]), SOURCE=m["token"], decimals=18, cap=10**9*UNITS,
                          minter=self.bridge if count>=3 else 0, spender=PAYER if count>=4 else 0,
                          pendingMinter=0, pendingSpender=0)
            selector=self.builds[name]["methodIdentifiers"]["balanceOf(address)"]
            for wallet,amount in zip(m["holders"],m["units"]):
                require(self.rpc("eth_call",{"to":target,"data":"0x"+selector+word(wallet)},number)
                        =="0x"+word(int(amount)), "Imported holder balance differs")
        else:
            fields.update(token=self.token,signer=ISSUER,maxPerClaim=50000*UNITS,dailyMintCap=500000*UNITS,
                          hardDailyCap=5000000*UNITS,pendingSigner=0)
        for method,expected in fields.items():
            selector=self.builds[name]["methodIdentifiers"][method+"()"]
            require(self.read(target,selector)=="0x"+word(expected),"Unexpected "+method)
        return decimal(number)

    def verify(self):
        rows=self.journal["steps"]
        safe_nonce,nonce=self.identify()
        require(nonce==self.journal["nonce"]+len(rows) and safe_nonce==self.journal["safeNonce"]+max(0,len(rows)-2),
                "Pending transaction or unexpected nonce. Do not resend.")
        blocks=[]
        for i,row in enumerate(rows):
            require(row["nonce"]==self.journal["nonce"]+i,"Wrong journal nonce")
            if i<2:
                blocks.append(self.check_deployed(i,row,len(rows)))
            else:
                require(row["action"]==ACTIONS[i-2] and row["safeNonce"]==self.journal["safeNonce"]+i-2,
                        "Unexpected Safe journal")
                self.verify_action(row)
        return blocks


def run(options):
    file=options.manifest.resolve()
    m=json.loads(file.read_text())
    require(both(lambda host: snapshot(rpc_at(host),m["block"],m["holders"]),SOURCES)==m,"Snapshot mismatch")
    if options.broadcast:
        require(file.name=="snapshot.json" and file.parent==options.state.parent.resolve() and
                m["snapshotHash"]==options.approved_hash, "Approve the frozen manifest only")
    public=json.loads((options.wallets/"safe-public.json").read_text())
    members=sorted(map(address,public["signers"]))
    require(len(members)==3 and address(public["safe"])==SAFE and public["threshold"]==2,
            "Invalid local username Safe")
    keys=[options.wallets/"signers"/("Signer-"+str(i)) for i in (1,2)]
    args=SimpleNamespace(owner=SAFE,deployer=DEPLOYER,members=members,keystore=options.wallets/"deployer",
                         payer_keystore=options.wallets/"deployer",signer=[address((p/"address.txt").read_text().strip()) for p in keys],
                         owner_keystore=[p/"key" for p in keys],max_gas=350000,max_fee_gwei=200,state=options.state)
    builds=plan.artifacts(full=True)
    record={"network":143,"safe":SAFE,"signer":ISSUER,"guardian":GUARDIAN,"payer":PAYER,"treasury":DEPLOYER,
            "snapshotHash":m["snapshotHash"],"sourceBlock":m["block"]}
    state=dict(record,steps=[])
    if options.state.exists():
        state=json.loads(options.state.read_text())
        require(all(state[k]==v for k,v in record.items()) and len(state["steps"])<=4,"Unexpected journal")
    clients=[Live(args,builds,m,Rpc(url),state) for url in NETWORKS]
    primary=clients[0]
    if "nonce" not in state:
        state["safeNonce"],state["nonce"]=both(lambda c:c.identify(),clients)
    for c in clients:
        c.setup()
    print("Stardust on Monad mainnet, chain 143")
    print("Source",m["block"],m["snapshotHash"],"base units",m["supply"],"holders",len(m["holders"]))
    print("Safe",SAFE,"deployer",DEPLOYER,"guardian",GUARDIAN,"voucher signer",ISSUER,"payer",PAYER)
    print("Token",primary.token,"bridge",primary.bridge,flush=True)
    if not state["steps"]:
        require(both(lambda c:c.call("minter",state["safeNonce"]).digest,clients),"Missing digest")
        require(both(lambda c:c.call("spender",state["safeNonce"]+1).digest,clients),"Missing digest")
        proposal=primary.proposal(0)
        require(proposal["runtimeSha256"]==clients[1].proposal(0)["runtimeSha256"],"Runtime disagreement")
        print("Simulated token",proposal,flush=True)
        for c in clients:
            rpc=c.rpc
            require(decimal(rpc("eth_getBalance",DEPLOYER,c.at))>=1_500_000_000_000_000_000,"Insufficient deployment reserve")
            require(0<decimal(rpc("eth_estimateGas",{"from":DEPLOYER,"data":c.init(NAMES[1])}))<2_100_000,"Bridge gas check failed")
    if options.broadcast:
        multisig.check_keys(args,Path(str(args.state)+".safe"))
    while True:
        blocks=both(lambda c:c.verify(),clients)
        i=len(state["steps"])
        if i==4:
            state.update(token=primary.token,bridge=primary.bridge,firstBlock=min(blocks),verified=True)
            if options.broadcast:save(args.state,state)
            print("Confirmed on both providers. First block",min(blocks))
            return
        if not options.broadcast:
            print("Read-only checks passed. Confirmed transactions",i)
            return
        if i<2:
            step=primary.proposal(i)
            other=clients[1].proposal(i)
            require(other["runtimeSha256"]==step["runtimeSha256"] and other["gas"]<=step["gas"],"Simulation mismatch")
            print("Deploy",step,"maximum gas fee in wei",step["gas"]*step["maxFeePerGas"])
            txid,raw=primary.sign(step)
        else:
            action=ACTIONS[i-2]
            call=primary.call(action,state["safeNonce"]+i-2)
            require(call.digest==clients[1].call(action,call.nonce).digest,"Safe hash disagreement")
            print("Safe CALL with zero value",action,"on",primary.token,"to",primary.bridge if i==2 else PAYER)
            print("Digest",call.digest,". Signers 1 and 2 authorize this single Safe action.")
            prompt="AUTHORIZE "+action.upper()
            require(input("Type "+prompt+" to continue    ")==prompt,"Cancelled")
            payload=call.execute(multisig.owner_signatures(args,call.digest))
            step=primary.plan(call,payload)
            clients[1].simulate(payload,step["gas"])
            print("Deployer submits to Safe. Maximum fee in wei",step["gas"]*step["maxFeePerGas"])
            txid,raw=primary.sign_payer(step,payload)
        require(txid.lower()==multisig.keccak(raw),"Signed hash changed")
        require(both(lambda c:c.identify(),clients)==(state["safeNonce"]+max(0,i-2),step["nonce"]),"Nonce changed")
        if i>=2:
            for c in clients:c.simulate(payload,step["gas"])
        step["tx"]=txid
        state["steps"].append(step)
        save(args.state,state)
        print("Saved transaction ID",txid,flush=True)
        require(primary.rpc("eth_sendRawTransaction",raw).lower()==txid,"Wrong hash. Do not resend.")
        for _ in range(45):
            if all((receipt:=c.rpc("eth_getTransactionReceipt",txid)) and
                   decimal(c.rpc("eth_getBlockByNumber","finalized",False)["number"])>=decimal(receipt["blockNumber"])
                   for c in clients):break
            time.sleep(2)
        else:raise RuntimeError("Finality pending. Do not resend.")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest",type=Path)
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--wallets",type=Path,required=True)
    parser.add_argument("--approved-hash")
    parser.add_argument("--broadcast",action="store_true")
    opt=parser.parse_args()
    os.umask(0o077)
    require(not opt.state.is_symlink() and opt.state.resolve()!=opt.manifest.resolve(),"Invalid journal location")
    with Path(str(opt.state)+".lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        run(opt)

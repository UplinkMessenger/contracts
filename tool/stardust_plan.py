"""Read-only Stardust rehearsal. No wallet access, signatures, broadcasts or writes."""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path
from mainnet_collectibles import ROOT, ENV, Rpc, address, cast, data_hash, require
from stardust_snapshot import array, rpc_at, snapshot, DEFAULT_RPC

SAFE = "0x39fe23cbfab7df7df07940749596dc210bae6d06"
OWNERS = "0x9050b9a2db32a2b52a34d5e44d35cdf6ce0926f287c220ddd5a2fa013258efc6"
TREASURY = "0xbeb2836305ef8a5d8968200e344c8cc709252a45"
PAYER = "0xe960525a3073300df4918dc6883efff60ae99b0d"
MARKET = "0x914c2cc6966be297b95217a4eac0799e6896afbf"
DIRECTORY = "0xc7d1a734ebe3dfffa1327dcfaa1df4558a13d8ea"
ISSUER = "0xd137a62792c41f2b3eee86d766e38a4944f20d52"
PINS = {
    "StardustMainnet": "a79ae327db8d8a907157db138c291093887595ceef4ca12e38fad72a13e8c9f6",
    "StardustBridgeV2": "246fcd7d6bc8376fcbc2ffa527f17772b73b8b422f08f9a78649a3250bbaf627",
}


def verify_roles(rpc, guardian, signer):
    def read(to, method):
        return rpc("eth_call", dict(to=to, data=cast("sig", method)), "finalized")
    require(int(rpc("eth_chainId"), 16) == 143, "Wrong network")
    require(int(read(DIRECTORY, "owner()"), 16) == int(SAFE, 16), "Username Safe changed")
    require(int(read(MARKET, "treasury()"), 16) == int(TREASURY, 16), "Wrong treasury")
    require(int(read(SAFE, "getThreshold()"), 16) == 2, "Unexpected threshold")
    raw = read(SAFE, "getOwners()")[2:]
    require(len(raw) == 320 and int(raw[:64], 16) == 32 and int(raw[64:128], 16) == 3, "Expected three owners")
    owners = sorted(address("0x" + raw[i+24:i+64]) for i in range(128, 320, 64))
    require(cast("keccak", "0x"+"".join(a[2:] for a in owners)) == OWNERS, "Username Safe membership changed")
    require(len(set([*owners, guardian, signer, PAYER, SAFE, TREASURY, ISSUER, MARKET, DIRECTORY])) == 11,
            "Separate each signing role")
    require(rpc("eth_getCode", PAYER, "finalized") == "0x", "Unexpected payer code")


def artifacts(full=False):
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(["forge", "build", "--offline", "--no-cache", "--quiet", "--out", out,
                        "src/StardustMainnet.sol", "src/StardustBridgeV2.sol"], cwd=ROOT, env=ENV, check=True)
        result = {}
        for name, digest in PINS.items():
            obj = json.loads((Path(out) / f"{name}.sol" / f"{name}.json").read_text())
            code = obj["bytecode"]["object"]
            require(data_hash(code) == digest, f"Review the {name} build")
            result[name] = obj if full else code
        return result


def constructors(manifest, guardian, signer, token):
    token_args = cast("abi-encode", "f(address,address,uint256,bytes32,uint256,address[],uint256[],bytes32)",
                      SAFE, guardian, str(manifest["block"]), manifest["blockHash"], manifest["supply"],
                      array(manifest["holders"]), array(manifest["units"]), manifest["snapshotHash"])
    bridge_args = cast("abi-encode", "f(address,address,address,address,uint256,uint256,uint256)",
                       token, signer, guardian, SAFE, *(str(n * 10**18) for n in (50000, 500000, 5000000)))
    return token_args, bridge_args


def plan(rpc, manifest, code, guardian, signer):
    verify_roles(rpc, guardian, signer)
    nonce = int(rpc("eth_getTransactionCount", TREASURY, "pending"), 16)
    require(nonce == int(rpc("eth_getTransactionCount", TREASURY, "latest"), 16), "Deployer already busy")
    token, bridge = [address(cast("compute-address", TREASURY, "--nonce", str(nonce+i))) for i in range(2)]
    for destination in (token, bridge):
        require(rpc("eth_getCode", destination, "latest") == "0x" and destination not in manifest["holders"],
                "Destination collision")
    token_args, bridge_args = constructors(manifest, guardian, signer, token)
    gas = []
    for name, args in zip(PINS, [token_args, bridge_args]):
        init = code[name] + args[2:]
        require(len(init) <= 2 + 49152*2, "Snapshot exceeds constructor size")
        estimate = int(rpc("eth_estimateGas", {"from": TREASURY, "data": init}), 16)
        require(21000 <= estimate <= 16000000, "Unexpected deployment gas")
        gas.append(estimate)
    return {"network": 143, "safe": SAFE, "deployer": TREASURY, "payer": PAYER, "nonce": nonce,
            "snapshotHash": manifest["snapshotHash"], "estimatedGas": gas,
            "gasPriceWei": int(rpc("eth_gasPrice"), 16),
            "pendingSafeCalls": [dict(target=token, value=0, data=cast("calldata", f+"(address)", a))
                                 for f, a in [("setMinter", bridge), ("setSpender", PAYER)]]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--guardian", type=address, required=True)
    parser.add_argument("--signer", type=address, required=True)
    parser.add_argument("--source", default=DEFAULT_RPC)
    args = parser.parse_args()
    frozen = json.loads(args.manifest.read_text())
    require(snapshot(rpc_at(args.source), frozen["block"], frozen["holders"]) == frozen, "Snapshot mismatch")
    build = artifacts()
    plans = [plan(Rpc(url), frozen, build, args.guardian, args.signer)
             for url in ("https://rpc.monad.xyz", "https://rpc2.monad.xyz")]
    require(plans[0]["nonce"] == plans[1]["nonce"] and plans[0]["pendingSafeCalls"] == plans[1]["pendingSafeCalls"],
            "RPC disagreement")
    print(json.dumps(plans, indent=2))

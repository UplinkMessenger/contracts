"""Build a read-only, exact Stardust snapshot. No deployer or signing keys."""
import argparse
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

TOKEN = "0xaeea20c8b730be209a62d8d82375662ac8a1d7ab"
FIRST = 86764027
DEFAULT_RPC = "https://testnet-rpc.monad.xyz"
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def rpc_at(url):
    require(url.startswith("https://"), "An HTTPS testnet endpoint is required")

    def rpc(method, params):
        data = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params)).encode()
        req = urllib.request.Request(url, data, {"Content-Type": "application/json", "User-Agent": "Uplink-Stardust/1"})
        with urllib.request.urlopen(req, timeout=20) as response:
            out = json.load(response)
        require(out.get("result") is not None and not out.get("error"), f"{method} failed")
        return out["result"]
    return rpc


def cast(*args):
    return subprocess.check_output(["cast", *args], text=True).strip()


def address(raw):
    require(re.fullmatch(r"0x[0-9a-fA-F]{40}", raw) and int(raw, 16), "Invalid holder")
    return raw.lower()


def array(items):
    return "[" + ",".join(map(str, items)) + "]"


def commitment(block, block_hash, supply, holders, units):
    encoded = cast("abi-encode", "f(uint256,address,uint256,bytes32,uint256,address[],uint256[])",
                   "10143", TOKEN, str(block), block_hash, str(supply), array(holders), array(units))
    return cast("keccak", encoded)


def snapshot(rpc, block, candidates, scan_from=None):
    require(int(rpc("eth_chainId", []), 16) == 10143, "Wrong source chain")
    height = int(rpc("eth_getBlockByNumber", ["finalized", False])["number"], 16)
    require(FIRST <= block <= height, "Choose a finalized block after deployment")
    tag = hex(block)

    def block_id():
        header = rpc("eth_getBlockByNumber", [tag, False])
        require(int(header["number"], 16) == block and re.fullmatch(r"0x[0-9a-f]{64}", header["hash"])
                and int(header["hash"], 16) != 0, "Invalid block header")
        return header["hash"]

    block_hash = block_id()
    addresses = {address(item) for item in candidates}
    if scan_from is not None:
        require(FIRST <= scan_from <= block, "Invalid log range")
        for start in range(scan_from, block + 1, 100):
            logs = rpc("eth_getLogs", [dict(address=TOKEN, topics=[TRANSFER],
                                            fromBlock=hex(start), toBlock=hex(min(block, start + 99)))])
            for row in logs:
                require(not row.get("removed") and row["address"].lower() == TOKEN and
                        row["topics"][0].lower() == TRANSFER, "Unexpected log")
                to = row["topics"][2]
                if int(to, 16):
                    addresses.add(address("0x" + to[-40:]))

    def read(data):
        word = rpc("eth_call", [dict(to=TOKEN, data=data), tag])
        require(re.fullmatch(r"0x[0-9a-fA-F]{64}", word), "Invalid token response")
        return int(word, 16)

    supply = read("0x18160ddd")
    require(0 < supply <= 10**27 and read("0x313ce567") == 18, "Unexpected token settings")
    amounts = {a: read("0x70a08231" + a[2:].zfill(64)) for a in sorted(addresses)}
    require(sum(amounts.values()) == supply, "Incomplete supply. Include all transfer recipients or scan Transfer logs.")
    require(block_id() == block_hash and read("0x18160ddd") == supply, "Source changed during read")
    holders = [a for a in amounts if amounts[a]]
    units = [str(amounts[a]) for a in holders]
    digest = commitment(block, block_hash, supply, holders, units)
    return dict(chain=10143, token=TOKEN, block=block, blockHash=block_hash, supply=str(supply),
                holders=holders, units=units, snapshotHash=digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc", default=DEFAULT_RPC)
    parser.add_argument("--block", type=int, required=True)
    parser.add_argument("--holders", type=Path, help="One public wallet per line, default stdin")
    parser.add_argument("--scan-from", type=int, help="Also include recipients of Transfer logs from this block")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", type=Path, help="Re-read all balances and compare with a frozen manifest")
    args = parser.parse_args()
    saved = json.loads(args.verify.read_text()) if args.verify else None
    candidates = saved["holders"] if saved else (args.holders.read_text() if args.holders else sys.stdin.read()).split()
    result = snapshot(rpc_at(args.rpc), args.block, candidates, args.scan_from)
    if saved is not None:
        require(saved == result, "Snapshot does not match the source")
    if args.output:
        with args.output.open("x") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
    print("Finalized block", args.block, "holders", len(result["holders"]), "base units", result["supply"],
          "commitment", result["snapshotHash"])


if __name__ == "__main__":
    main()

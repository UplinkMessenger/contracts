"""Read-only guards for the Team Uplink cutover. Never reads a wallet or a private relay file."""
import argparse
import hashlib
import http.client
import json
from pathlib import Path

from mainnet_collectibles import Rpc, data_hash, require, word

SOURCE = "0xd6748b835132fb58c0cbf7f154bb92f930cd35af"
SOURCE_BLOCK = 92499883
BLOCK_HASH = "0x657e8875c156aeae35fbd679b210db84ebe478d864577c188da893fdbe711c29"
TEAM = "0x5fc4b51cc62a1dd3c6c9d3f69b1703bbf2be659f"
SAFE = "0x39fe23cbfab7df7df07940749596dc210bae6d06"
REVIEWERS = ("0x4da0e2113680004e1e2589eaa4fd0fb4e7105b14", "0xcf7925847590b58331147569b6c1d703edfdaf95")
ARCHIVE = "8e0bd2c405df3dcb7d743980ba242f52f2e65b9da8e316bea91c2c3d2b39bae4"
RUNTIME = "dddd97f4d8b17dc1587deaac85a8f155e409d186a3ee83371ddeadcf433985fe"


def roster(chain):
    return "0x" + "".join(word(n) for n in (chain, 64, len(REVIEWERS), *REVIEWERS))


def check_source(rpc):
    require(int(rpc("eth_chainId"), 16) == 10143, "Wrong source network")
    block = rpc("eth_getBlockByNumber", hex(SOURCE_BLOCK), False)
    require(block["hash"] == BLOCK_HASH, "Source block changed")
    for tag in (hex(SOURCE_BLOCK), "finalized"):
        response = rpc("eth_call", {"to": SOURCE, "data": "0xa5de3619"}, tag)
        require(response.lower() == roster(10143), "Source membership changed")


def check_target(rpc):
    require(int(rpc("eth_chainId"), 16) == 143, "Wrong target network")
    require(data_hash(rpc("eth_getCode", TEAM, "finalized")) == RUNTIME, "Registry bytecode mismatch")
    for selector, expected in (("0x8da5cb5b", "0x" + word(SAFE)), ("0xa5de3619", roster(143))):
        answer = rpc("eth_call", {"to": TEAM, "data": selector}, "finalized")
        require(answer.lower() == expected, "Registry ownership or reviewer mismatch")


def public(route):
    conn = http.client.HTTPSConnection("satellite.im", timeout=20)
    try:
        conn.request("GET", f"/market/{route}", headers={"Cache-Control": "no-cache"})
        res = conn.getresponse()
        require(res.status == 200, "Marketplace unavailable")
        data = json.loads(res.read(2**20))
        require(data["ok"] is True and data["v"] == 1, "Unexpected marketplace format")
        return data
    finally:
        conn.close()


def check_public(archive, catalog, withdrawals):
    require(hashlib.sha256(archive).hexdigest() == ARCHIVE, "Different core approval snapshot")
    frozen = json.loads(archive)
    by_id = {item["plugin"]: item for item in frozen["approvals"]}
    require(len(catalog["plugins"]) == len(by_id), "Public listing count changed")
    for item in catalog["plugins"]:
        approved = by_id.pop(item["id"], None)
        require(approved and item["approval"] == approved and item["version"] == approved["version"]
                and item["sha256"] == approved["sha256"], "A public approval or file changed")
    require(not by_id and withdrawals["revoked"] == [] and withdrawals["retired"] == [],
            "Public approval, revocation or retirement changed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Path to core/vectors/team_cutover.json")
    parser.add_argument("--verify-deployed", action="store_true",
                        help="Check the finalized mainnet registry instead of the source")
    args = parser.parse_args()
    if args.verify_deployed:
        for url in ("https://rpc.monad.xyz", "https://rpc2.monad.xyz"):
            check_target(Rpc(url))
    else:
        for url in ("https://testnet-rpc.monad.xyz", "https://rpc.ankr.com/monad_testnet"):
            check_source(Rpc(url))
    check_public(args.archive.read_bytes(), public("catalog"), public("revoked"))
    print("Verified roster and ten public releases. Check the two superseded versions in the relay ledger separately.")


if __name__ == "__main__":
    main()

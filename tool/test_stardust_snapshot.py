import unittest
from stardust_snapshot import FIRST, TOKEN, snapshot
from stardust_plan import verify_roles, SAFE, TREASURY, PAYER

A, B = ("0x" + c * 40 for c in "ab")


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.height = FIRST + 100
        self.chain = 10143
        self.supply = 10**18
        self.block_hash = "0x" + "ae"*32
        self.blocks = []

    def rpc(self, method, params):
        if method == "eth_chainId":
            return hex(self.chain)
        if method == "eth_getBlockByNumber":
            return {"number": hex(self.height), "hash": self.block_hash}
        if method == "eth_getLogs":
            from stardust_snapshot import TRANSFER
            return [{"address": TOKEN, "topics": [TRANSFER, "0x"+"0"*64, "0x"+"0"*24+B[2:]]}]
        self.assertEqual("eth_call", method)
        call, block = params
        self.assertEqual(call["to"], TOKEN)
        self.blocks.append(block)
        result = {"0x18160ddd": self.supply, "0x313ce567": 18,
                  "0x70a08231"+"0"*24+A[2:]: 1, "0x70a08231"+"0"*24+B[2:]: 10**18-1}[call["data"]]
        return f"0x{result:064x}"

    def test_exact_fraction_transferred_to_an_unlinked_wallet(self):
        manifest = snapshot(self.rpc, self.height, [A, A], FIRST)
        self.assertEqual([A, B], manifest["holders"])
        self.assertEqual(["1", str(self.supply-1)], manifest["units"])
        self.assertEqual({hex(self.height)}, set(self.blocks))
        self.assertEqual(manifest, snapshot(self.rpc, self.height, [B, A]))

    def test_missing_holder_wrong_network_future_or_reorg(self):
        with self.assertRaises(ValueError):
            snapshot(self.rpc, self.height, [A])
        with self.assertRaises(ValueError):
            snapshot(self.rpc, self.height+1, [A, B])
        self.chain = 143
        with self.assertRaises(ValueError):
            snapshot(self.rpc, self.height, [A, B])
        self.chain = 10143

        def reorg(method, params):
            result = self.rpc(method, params)
            if method == "eth_call":
                self.block_hash = "0x" + "ba"*32
            return result
        with self.assertRaises(ValueError):
            snapshot(reorg, self.height, [A, B])

    def test_reject_same_threshold_different_safe_members(self):
        def wrong_members(method, *args):
            if method == "eth_chainId":
                return "0x8f"
            data = args[0]["data"]
            return {"0x8da5cb5b": SAFE, "0x61d027b3": TREASURY, "0xe75235b8": "0x2",
                    "0xa0e67e2b": "0x"+"20".zfill(64)+"3".zfill(64)+"".join(a[2:].zfill(64) for a in [A, B, PAYER])}[data]
        with self.assertRaisesRegex(RuntimeError, "membership"):
            verify_roles(wrong_members, A, B)


if __name__ == "__main__":
    unittest.main()

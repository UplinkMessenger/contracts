"""Offline tests of the public RelayProofs import and deployment readback."""
import json
import unittest
from functools import lru_cache

import relay_proofs_plan as plan


@lru_cache(maxsize=None)
def sig(method):
    return plan.cast("sig", method)


def packed(*args):
    return "0x" + "".join(map(plan.word, args))


class ProofsPlanTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads(plan.MANIFEST.read_text())
        self.latest = plan.START - 1
        self.block_hash = plan.BLOCK_HASH

    def source(self, method, *params):
        if method == "eth_chainId":
            return hex(10143)
        if method == "eth_getBlockByNumber":
            return dict(number=hex(plan.HEIGHT), hash=self.block_hash,
                        timestamp=hex(plan.START * 86400 + 3600))
        self.assertEqual(method, "eth_call")
        request, block = params
        self.assertEqual(request["to"], plan.SOURCE)
        data = request["data"]
        if block == "finalized":
            self.assertEqual(data, sig("lastDay()"))
            return packed(self.latest)
        self.assertEqual(block, hex(plan.HEIGHT))
        if data == sig("lastDay()"):
            return packed(plan.START - 1)
        if data == sig("quorum()"):
            return packed(5)
        if data.startswith(sig("watchers(address)")):
            self.assertIn("0x" + data[-40:], self.manifest["watchers"])
            return packed(plan.FIRST, 0)
        self.assertTrue(data.startswith(sig("dayOf(uint32)")))
        return packed(*self.manifest["days"][int(data[10:], 16) - plan.FIRST])

    def test_public_replay_and_commitment(self):
        self.assertEqual(plan.snapshot(self.source), self.manifest)
        self.assertEqual(plan.commitment(self.manifest), plan.HASH)
        self.manifest["days"][-1][4] += 1
        self.assertNotEqual(plan.commitment(self.manifest), plan.HASH)

    def test_reject_reorg_or_new_source_day(self):
        self.latest += 1
        with self.assertRaisesRegex(RuntimeError, "Source advanced"):
            plan.snapshot(self.source)
        self.latest -= 1
        self.block_hash = "0x" + "00" * 32
        with self.assertRaisesRegex(RuntimeError, "changed source block"):
            plan.snapshot(self.source)

    def test_verify_every_readback(self):
        roles = {
            "owner()": plan.SAFE, "keeper()": plan.PAYER, "quorum()": 5, "lastDay()": self.latest,
            "FIRST_MAINNET_DAY()": plan.START, "SOURCE()": plan.SOURCE, "SOURCE_BLOCK()": plan.HEIGHT,
            "SOURCE_BLOCK_HASH()": plan.BLOCK_HASH, "HISTORY_HASH()": plan.HASH,
            "pendingKeeper()": 0, "pendingOwner()": 0,
        }
        identifiers = {name: sig(name)[2:] for name in [*roles, "watchers(address)", "dayOf(uint32)"]}
        obj = {"methodIdentifiers": identifiers}
        reads = {identifiers[k]: packed(v) for k, v in roles.items()}
        for addr in self.manifest["watchers"]:
            reads[identifiers["watchers(address)"] + plan.word(addr)] = packed(plan.FIRST, 0)
        for day, item in enumerate(self.manifest["days"], plan.FIRST):
            reads[identifiers["dayOf(uint32)"] + plan.word(day)] = packed(*item)
        plan.verify_contract(reads.__getitem__, obj, self.manifest)
        self.assertEqual(len(reads), 11 + 20 + 17)
        for selector in reads:
            with self.subTest(selector=selector), self.assertRaises(RuntimeError):
                plan.verify_contract(lambda key: "0x" if key == selector else reads[key], obj, self.manifest)


if __name__ == "__main__":
    unittest.main()

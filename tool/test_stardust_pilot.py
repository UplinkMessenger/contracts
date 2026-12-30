"""Public preflight and Safe calldata fixtures. Never use wallets or an RPC."""
import json
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import stardust_pilot as pilot
from mainnet_collectibles import ROOT, ZERO, cast, word


NOW = int(datetime(2027, 1, 20, 12, tzinfo=timezone.utc).timestamp())
CLAIM = "0x" + "11" * 32
DEPOSIT = "0x" + "22" * 32
BLOCK_HASH = "0x" + "33" * 32
TERMS = dict(sale=pilot.SALE, runtime=pilot.SALE_RUNTIME)
PENDING = dict(pendingDailyMintCap=pilot.INCREASED, pendingMaxPerClaim=pilot.AMOUNT,
               pendingLimitsAt=NOW)
APPROVED = dict(pilotMonth=202701, pilotRecipient=int(pilot.SAFE, 16), pilotRemaining=pilot.AMOUNT)
FUNDED = dict(**APPROVED, pilotStatus=1, safeBalance=pilot.AMOUNT)


def state(**changes):
    base = dict(**TERMS, mintable=pilot.REWARDS, safe=pilot.SAFE, timestamp=NOW, nonce=5, block=210, blockHash=BLOCK_HASH,
                dailyMintCap=pilot.REWARDS, pendingDailyMintCap=0, pendingMaxPerClaim=0,
                pendingLimitsAt=0, pilotStatus=0, pilotMonth=0, pilotRecipient=0, pilotRemaining=0,
                paused=1, activated=0, saleBalance=0, safeBalance=0, totalSupply=98_524 * pilot.UNIT)
    return {**base, **changes}


def rpc(claim=True, ts=NOW, block=200):
    tx = CLAIM if claim else DEPOSIT
    target = pilot.BRIDGE if claim else pilot.SAFE
    owner = "0x" + word(pilot.SAFE)

    def log(contract, *topics):
        return dict(address=contract, topics=list(topics), data="0x" + word(pilot.AMOUNT),
                    transactionHash=tx, blockHash=BLOCK_HASH)

    logs = ([log(pilot.BRIDGE, pilot.CLAIMED, pilot.PILOT_ID, owner),
             log(pilot.TOKEN, pilot.TRANSFER, "0x" + word(0), owner)] if claim else
            [log(pilot.TOKEN, pilot.TRANSFER, owner, "0x" + word(pilot.SALE))])
    receipt = dict(status="0x1", transactionHash=tx, to=target, blockNumber=hex(block),
                   blockHash=BLOCK_HASH, transactionIndex="0x0", logs=logs)
    header = dict(number=hex(block), hash=BLOCK_HASH, timestamp=hex(ts))
    return Mock(side_effect=lambda method, *_: {"eth_getTransactionReceipt": receipt,
                                                "eth_getBlockByNumber": header}[method]), receipt


class TestPilot(unittest.TestCase):
    def test_fixed_abi_and_digest(self):
        cases = [
            ("propose", pilot.BRIDGE, "setLimits(uint256,uint256)", [pilot.AMOUNT, pilot.INCREASED]),
            ("accept", pilot.BRIDGE, "acceptLimits()", []),
            ("approve", pilot.SALE, "approvePilot(uint256)", [202701]),
            ("deposit", pilot.TOKEN, "transfer(address,uint256)", [pilot.SALE, pilot.AMOUNT]),
            ("activate", pilot.SALE, "unpause()", []),
            ("restore", pilot.BRIDGE, "setLimits(uint256,uint256)", [pilot.AMOUNT, pilot.REWARDS]),
        ]
        for action, target, method, args in cases:
            data = cast("calldata", method, *map(str, args))
            self.assertEqual(pilot.encode(action, pilot.SALE, 202701), (target, data))
            item = pilot.call(action, target, data, 5)
            selector = "getTransactionHash(address,uint256,bytes,uint8,uint256,uint256,uint256,address,address,uint256)"
            self.assertEqual("0x" + item.getter(), cast("calldata", selector, target, "0", data, "0", "0",
                                                      "0", "0", ZERO, ZERO, "5"))
            self.assertNotEqual(item.digest, pilot.call(action, target, data, 6).digest)
            with self.assertRaises(RuntimeError):
                pilot.call(action, pilot.TREASURY, data, 5)
            with self.assertRaises(RuntimeError):
                pilot.call(action, target, data + word(0), 5)
        self.assertEqual(cast("keccak", "Uplink.Stardust.Sale.Pilot.v1/143/50000"), pilot.PILOT_ID)
        self.assertEqual(cast("sig-event", "Claimed(bytes32,address,uint256)"), pilot.CLAIMED)
        self.assertEqual(cast("sig-event", "Transfer(address,address,uint256)"), pilot.TRANSFER)

    def test_unsigned_reference_reproduces_digest_and_checksum(self):
        archive = json.loads((ROOT / "docs/STARDUST_PILOT_PROPOSAL.json").read_text())
        self.assertNotIn("transactions", archive)
        sample = archive["historicalReview"]
        item = pilot._plan("propose", state())
        self.assertEqual(item.digest, "0xef32e9730f5690526742b41a0e8401c8d89c2cb67e11318ae597a695c6290e83")
        inputs = state(action="propose", digest=item.digest, timestamp=sample["createdAt"] // 1000,
                       data="0x" + item.data, target=item.target, value=0)
        self.assertEqual(pilot.builder(inputs), sample)
        for field, bad in dict(target=pilot.SALE, value=1, nonce=10, data="0x", safe=pilot.TREASURY).items():
            with self.assertRaises(RuntimeError):
                pilot.builder({**inputs, field: bad})

    def test_no_reproposal_or_window_bypass(self):
        for when in (NOW - 1, NOW + pilot.WINDOW + 1):
            with self.assertRaises(RuntimeError):
                pilot._plan("accept", state(**PENDING, timestamp=when))
        for when in (NOW, NOW + pilot.WINDOW):
            self.assertEqual(pilot._plan("accept", state(**PENDING, timestamp=when)).data, "13e42fdf")
        for item in [state(**PENDING), state(pilotStatus=1), state(dailyMintCap=pilot.INCREASED),
                     state(totalSupply=10**27), state(pendingDailyMintCap=1)]:
            with self.assertRaises(RuntimeError):
                pilot._plan("propose", item)
        with self.assertRaises(RuntimeError):
            pilot._plan("accept", {**state(**PENDING), "pendingDailyMintCap": 2_500_000 * pilot.UNIT})
        with self.assertRaises(RuntimeError):
            pilot._plan("restore", state(dailyMintCap=pilot.INCREASED))
        self.assertEqual(pilot._plan("restore", state(**PENDING)).target, pilot.BRIDGE)
        self.assertEqual(pilot._plan("restore", state(**FUNDED, dailyMintCap=pilot.INCREASED)).target, pilot.BRIDGE)

    def test_december_uses_existing_limit_only_after_cancellation(self):
        ts = int(datetime(2026, 12, 30, 19, tzinfo=timezone.utc).timestamp())
        plan = pilot._plan("approve", state(timestamp=ts))
        self.assertEqual("0x" + plan.data, cast("calldata", "approvePilot(uint256)", "202612"))
        for action in ("propose", "accept"):
            with self.assertRaises(RuntimeError):
                pilot.prepare(action)
        for action in ("deposit", "activate"):
            grant = state(**FUNDED, timestamp=ts, saleBalance=pilot.AMOUNT if action == "activate" else 0)
            grant["pilotMonth"] = 202612
            self.assertEqual(pilot._plan(action, grant).action, action)
            for bad in (PENDING, dict(dailyMintCap=pilot.INCREASED)):
                with self.assertRaises(RuntimeError):
                    pilot._plan(action, {**grant, **bad})

    def test_approved_month_paused_sale_and_exact_funding(self):
        ready = state()
        self.assertEqual(pilot._plan("approve", ready).data, "224b670e" + word(202701))
        for bad in (dict(pilotRecipient=1), dict(pilotStatus=1), dict(pilotMonth=202701), dict(saleBalance=1),
                    dict(runtime=CLAIM), dict(sale=pilot.TREASURY), dict(paused=0), dict(activated=1),
                    dict(dailyMintCap=pilot.INCREASED), dict(pendingLimitsAt=1), dict(mintable=pilot.REWARDS - 1),
                    dict(totalSupply=10**27 - pilot.REWARDS + 1), PENDING):
            with self.assertRaises(RuntimeError):
                pilot._plan("approve", {**ready, **bad})
        self.assertEqual(pilot._plan("deposit", state(**FUNDED)).target, pilot.TOKEN)
        self.assertEqual(pilot._plan("activate", state(**FUNDED, saleBalance=pilot.AMOUNT)).target, pilot.SALE)
        for action, bad in [("deposit", dict(safeBalance=0)), ("deposit", dict(pilotRecipient=1)),
                            ("deposit", dict(pilotMonth=202702)), ("deposit", dict(pilotStatus=0)),
                            ("deposit", dict(saleBalance=1)), ("activate", dict(saleBalance=pilot.AMOUNT + 1)),
                            ("activate", dict(saleBalance=pilot.AMOUNT - 1))]:
            with self.assertRaises(RuntimeError):
                pilot._plan(action, {**state(**FUNDED), **bad})

    def test_finalized_events_only_and_issuance_month(self):
        for funding, tx in [(True, CLAIM), (False, DEPOSIT)]:
            node, receipt = rpc(funding)
            self.assertEqual(pilot._receipt(node, state(**FUNDED), tx, funding), (200, 0, BLOCK_HASH))
            for key, value in dict(removed=True, blockHash=CLAIM, transactionHash=BLOCK_HASH,
                                   data="0x" + word(1), address=pilot.TREASURY, topics=[]).items():
                with patch.dict(receipt["logs"][0], {key: value}), self.assertRaises(RuntimeError):
                    pilot._receipt(node, state(**FUNDED), tx, funding)
            for key, value in dict(status="0x0", blockNumber="0x1", logs=[], to=pilot.SALE,
                                   logsExtra=deepcopy(receipt["logs"]) * 2).items():
                key = "logs" if key == "logsExtra" else key
                with patch.dict(receipt, {key: value}), self.assertRaises(RuntimeError):
                    pilot._receipt(node, state(**FUNDED), tx, funding)
            with self.assertRaises(RuntimeError):
                pilot._receipt(node, state(**FUNDED, block=199), tx, funding)
        grant, _ = rpc(ts=NOW - 31 * 86400)
        with self.assertRaises(RuntimeError):
            pilot._receipt(grant, state(**FUNDED), CLAIM, True)
        # A transfer can happen later, after a valid issuance in the approved month.
        paid, _ = rpc(False, ts=NOW + 31 * 86400)
        pilot._receipt(paid, state(**FUNDED), DEPOSIT, False)

    def test_no_write_rpc_and_no_provider_disagreement(self):
        with self.assertRaises(RuntimeError):
            pilot.Rpc(pilot.RPCS[0])("eth_sendRawTransaction", "0x")
        with self.assertRaises(RuntimeError):
            pilot.both((1, 2), lambda n: n)

    def test_prove_two_matching_receipts_in_order(self):
        def provider(payment_block):
            grant, _ = rpc()
            paid, _ = rpc(False, block=payment_block)
            return Mock(side_effect=lambda method, tx, *args:
                        (grant if tx in (CLAIM, hex(200)) else paid)(method, tx, *args))
        pilot._evidence([provider(201), provider(201)], state(**FUNDED), CLAIM, DEPOSIT, "activate")
        for a, b in ((199, 199), (201, 203)):
            with self.assertRaises(RuntimeError):
                pilot._evidence([provider(a), provider(b)], state(**FUNDED), CLAIM, DEPOSIT, "activate")


if __name__ == "__main__":
    unittest.main()

"""Offline rehearsal of one CREATE. All RPC, signatures and receipts are synthetic."""

from contextlib import redirect_stdout
from functools import lru_cache
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import mainnet_batch as batch
from mainnet_collectibles import DIRECTORY, MARKET, GWEI, word


TARGET = "0x3706ba2996fb2e59e2c2c86136d9a6d2d3a525e1"
CODE_HASH = "0x4ca104fa289d69a7f6d0000f8a049f644daf2a6bb6093e57c01cb69eee915d79"
TX = "0x" + "ab" * 32
BLOCK = "0x" + "42" * 32
RAW = "fake-payload-never-persist"


def runtime(artifact):
    # solc immutable slots, in the pinned OpenZeppelin EIP712 declaration
    # order, followed by the collection. Test the finished bytecode separately
    # from the deployment script's unordered immutable comparison.
    bytecode = artifact["deployedBytecode"]
    refs = bytecode["immutableReferences"]
    fields = [
        "fb94b459d4e937f5a646ef54342f431b2d3df11a5851de6ec590c386bf142561",
        word(143), word(TARGET),
        "220811af83b62e94cb0946f9beac043bd85310ea75c7d817e56f69b5705b583d",
        "c89efdaa54c0f20c7adf612882df0950f5a951637e0307cdcb4c672f298b8bc6",
        b"Uplink Batch Registrar".hex().ljust(62, "0") + "16",
        b"1".hex().ljust(62, "0") + "01", word(batch.COLLECTION),
    ]
    assert len(fields) == len(refs)
    code = bytearray.fromhex(bytecode["object"][2:])
    for slot, value in zip(sorted(refs, key=int), fields):
        for ref in refs[slot]:
            pos = ref["start"]
            code[pos:pos + 32] = bytes.fromhex(value)
    return "0x" + code.hex()


class BatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.builds = {**batch.base.artifacts(), batch.NAME: batch.build()}
        cls.code = runtime(cls.builds[batch.NAME])
        cls.init = cls.builds[batch.NAME]["bytecode"]["object"] + word(batch.COLLECTION)
        # Cache the local cast computations for unchanged input across cases.
        cache = patch.object(batch, "keccak", lru_cache(maxsize=32)(batch.keccak))
        cache.start()
        cls.addClassCleanup(cache.stop)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        launch = root / "names" / "launch.json"
        launch.parent.mkdir()
        self.journal = launch.with_name("username-batch-143.json")
        roles = dict(owner="0x" + "11" * 20, guardian="0x" + "22" * 20,
                     issuer=batch.ISSUER, deployer=batch.TREASURY)
        steps = [dict(contract=DIRECTORY, address=batch.DIRECTORY, block=10),
                 dict(contract=MARKET, address=batch.COLLECTION, block=20)]
        members = ["0x" + f"{i:040x}" for i in (5, 6, 7)]
        launch.write_text(json.dumps(dict(chain=143, roles=roles, members=members, steps=steps)))
        actions = [dict(action="appoint", safeNonce=0), dict(action="activate", safeNonce=1)]
        Path(str(launch) + ".safe.json").write_text(json.dumps(actions))
        stardust = root / "stardust-mainnet-143" / "launch.json"
        stardust.parent.mkdir()
        history = json.loads((batch.base.ROOT / "deployments/stardust-mainnet.json").read_text())
        later = [dict(action=k, safeNonce=i, tx=history["transactions"][k]["hash"])
                 for i, k in enumerate(("minter", "spender"), start=2)]
        stardust.write_text(json.dumps({"steps": [{}, {}, *later]}))

        self.count, self.pending = 12, 12
        self.estimate, self.price, self.tip, self.balance = 1_200_000, 100 * GWEI, 2 * GWEI, 10**18
        self.occupied, self.sent, self.lost = False, 0, False
        self.getters = {}
        for name, address, fields in [
            (DIRECTORY, batch.DIRECTORY, dict(registrar=batch.COLLECTION, pendingRegistrar=0, paused=0)),
            (MARKET, batch.COLLECTION, dict(signer=batch.ISSUER, active=1, treasury=batch.TREASURY,
                                           MINT_PRICE=10**18, pendingSigner=0, SALE_FEE_BPS=300)),
            (batch.NAME, TARGET, dict(collection=batch.COLLECTION, PRICE=10**18, MAX_ITEMS=50,
                                      ITEM_GAS=450000, ROW_OVERHEAD=15000, BATCH_OVERHEAD=100000, REFUND_GAS=50000)),
        ]:
            for field, value in fields.items():
                selector = self.builds[name]["methodIdentifiers"][field + "()"]
                self.getters[address, "0x" + selector] = "0x" + word(value)

        self.receipt = dict(blockNumber="0x2a", blockHash=BLOCK, status="0x1", transactionHash=TX,
                            contractAddress=TARGET, gasUsed=hex(1_200_000), effectiveGasPrice=hex(self.price))
        self.receipt["from"] = batch.TREASURY
        self.tx = dict(type="0x2", chainId="0x8f", value="0x0", nonce="0xc", gas=hex(1_380_000),
                       maxFeePerGas=hex(120 * GWEI), maxPriorityFeePerGas=hex(self.tip), to=None,
                       input=self.init, hash=TX, blockHash=BLOCK, accessList=[])
        self.tx["from"] = batch.TREASURY
        self.nodes = [batch.Companion(launch, self.journal, None, self.builds, self.rpc) for _ in range(2)]
        self.node = self.nodes[0]
        for node in self.nodes:
            # Bypass only the existing Safe fixture suite. Leave the helper's
            # preflight, transaction, registry, receipt and code checks intact.
            node.height, node.at = 42, {"blockHash": BLOCK, "requireCanonical": True}
            node.network = Mock()
            node.verify_safe = Mock(return_value=4)
            node.verify_action = Mock(return_value=17)
            node.verify = Mock()
            node.sign = Mock(return_value=(TX, RAW))
        for guard in (patch.object(batch.time, "sleep"), patch.object(batch.base.Rpc, "__call__",
                                                                     side_effect=AssertionError("Live RPC forbidden"))):
            guard.start()
            self.addCleanup(guard.stop)

    def rpc(self, method, *params):
        if method == "eth_getTransactionCount":
            return hex(self.pending if params[1] == "pending" else self.count)
        if method == "eth_getCode":
            self.assertEqual(params[0], TARGET)
            return "0x" if params[1] == "latest" and not self.occupied else self.code
        if method == "eth_estimateGas":
            self.assertEqual(params[0], {"from": batch.TREASURY, "nonce": "0xc", "value": "0x0", "data": self.init})
            return hex(self.estimate)
        if method == "eth_getBlockByNumber":
            return {"baseFeePerGas": hex(self.price), "hash": BLOCK}
        if method == "eth_maxPriorityFeePerGas":
            return hex(self.tip)
        if method == "eth_getBalance":
            return hex(self.balance)
        if method == "eth_call":
            tx = params[0]
            self.assertEqual(params[1], self.node.at)
            if "to" in tx:
                return self.getters[tx["to"], tx["data"]]
            self.assertEqual(tx, {"from": batch.TREASURY, "nonce": "0xc", "value": "0x0", "data": self.init,
                                  "gas": hex((self.estimate * 115 + 99) // 100)})
            return self.code
        if method == "eth_getTransactionReceipt":
            self.assertEqual(params, (TX,))
            return self.receipt
        if method == "eth_getTransactionByHash":
            self.assertEqual(params, (TX,))
            return self.tx
        if method == "eth_sendRawTransaction":
            self.assertEqual(params, (RAW,))
            self.assertEqual(json.loads(self.journal.read_text())["tx"], TX)
            self.assertNotIn(RAW, self.journal.read_text())
            self.sent += 1
            if self.lost:
                raise RuntimeError("Lost reply")
            return TX
        self.fail(method)

    def invoke(self, send=False):
        with redirect_stdout(StringIO()):
            batch.run(self.nodes, self.journal, send)

    def test_zero_value_creation_and_independent_runtime_pin(self):
        self.assertEqual(batch.keccak(self.code), CODE_HASH)
        step = self.node.quote()
        self.assertEqual((step["nonce"], step["address"], step["codeHash"]), (12, TARGET, CODE_HASH))
        self.assertEqual(step["gas"], 1_380_000)
        self.assertEqual(step["maxFeePerGas"], 120 * GWEI)
        self.assertEqual(batch.MAX_FEE, 223_296_240_000_000_000)
        self.invoke()
        self.assertFalse(self.journal.exists())
        self.node.sign.assert_not_called()
        self.assertEqual(self.sent, 0)

    def test_exact_code_hash_catches_swapped_immutable_slots(self):
        # The underlying runtime template and set of immutable values would
        # both match if the cached domain separator and chain ID traded places.
        refs = self.builds[batch.NAME]["deployedBytecode"]["immutableReferences"]
        a, b = [refs[key][0]["start"] for key in sorted(refs, key=int)[:2]]
        code = bytearray.fromhex(self.code[2:])
        code[a:a + 32], code[b:b + 32] = code[b:b + 32], code[a:a + 32]
        self.code = "0x" + code.hex()
        with self.assertRaises(RuntimeError):
            self.invoke(True)
        self.node.sign.assert_not_called()

    def test_limits_apply_before_signing_including_margin(self):
        for field, value in (("estimate", 0), ("estimate", 1_618_089), ("estimate", 1_739_131), ("price", 0),
                             ("price", 118 * GWEI + 1), ("tip", 2 * GWEI + 1),
                             ("balance", 1_380_000 * 120 * GWEI - 1), ("occupied", True),
                             ("pending", 13), ("code", "0x1234")):
            with self.subTest(field=field), patch.object(self, field, value), self.assertRaises(RuntimeError):
                self.invoke(True)
        self.count = self.pending = 13
        with self.assertRaises(RuntimeError):
            self.invoke(True)
        self.node.sign.assert_not_called()
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.sent, 0)

    def test_safe_and_registry_must_match_before_signing(self):
        self.node.verify_safe.return_value = 5
        with self.assertRaisesRegex(RuntimeError, "Safe actions"):
            self.invoke(True)
        self.node.verify_safe.return_value = 4
        for getter in self.getters:
            if getter[0] != TARGET:
                with patch.dict(self.getters, {getter: "0x" + word(9)}), self.assertRaises(RuntimeError):
                    self.invoke(True)
        self.node.sign.assert_not_called()
        self.assertEqual(self.sent, 0)

    def test_both_quotes_and_post_review_terms_must_agree(self):
        step = self.node.quote()
        changed = dict(step, gas=step["gas"] + 1)
        with patch.object(self.nodes[1], "quote", return_value=changed), self.assertRaises(RuntimeError):
            self.invoke(True)
        self.node.sign.assert_not_called()

        def change_quote(_):
            self.estimate += 50
            return TX, RAW

        self.node.sign.side_effect = change_quote
        with self.assertRaises(RuntimeError):
            self.invoke(True)
        self.node.sign.assert_called_once()
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.sent, 0)

    def test_transaction_only_permits_the_reviewed_creation(self):
        step = self.node.quote()
        self.node.check_tx(step, self.tx)
        edits = dict(input=self.init[:-2] + "00", value="0x1", chainId="0x1", type="0x0", nonce="0xb",
                     gas="0x1", maxFeePerGas="0x0", maxPriorityFeePerGas="0x1", accessList=[{}],
                     to=batch.COLLECTION, hash="0x0")
        edits["from"] = TARGET
        for field, value in edits.items():
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                self.node.check_tx(step, {**self.tx, field: value})

    def test_reject_other_deployments_and_inconsistent_receipts(self):
        step = dict(self.node.quote(), tx=TX)
        for field, value in dict(address=batch.COLLECTION, collection=TARGET, nonce=13, chain=1, codeHash=BLOCK,
                                 gas=1_860_803, maxFeePerGas=120 * GWEI + 1, tx="0x11").items():
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                self.node.check_step({**step, field: value})
        for field, value in dict(status="0x0", blockHash=TX, transactionHash=BLOCK, contractAddress=batch.COLLECTION,
                                 gasUsed=hex(step["gas"] + 1), effectiveGasPrice=hex(120 * GWEI + 1)).items():
            with self.subTest(field=field), patch.dict(self.receipt, {field: value}), self.assertRaises(RuntimeError):
                self.node.finalized(step)
        with patch.object(self, "code", "0x6000"), self.assertRaises(RuntimeError):
            self.node.finalized(step)
        getter = (TARGET, "0x8d859f3e")
        with patch.dict(self.getters, {getter: "0x" + word(1)}), self.assertRaises(RuntimeError):
            self.node.finalized(step)

    def test_only_one_node_submits_and_both_verify(self):
        self.invoke(True)
        verified = self.journal.read_bytes()
        self.assertEqual(json.loads(verified)["blockHash"], BLOCK)
        self.assertNotIn(RAW.encode(), verified)
        self.invoke()
        self.assertEqual(self.journal.read_bytes(), verified)
        self.assertEqual(self.sent, 1)
        self.node.sign.assert_called_once()
        self.nodes[1].sign.assert_not_called()

    def test_lost_response_pending_and_finalized_journal_never_resend(self):
        self.lost = True
        with self.assertRaisesRegex(RuntimeError, "Lost reply"):
            self.invoke(True)
        pending = self.journal.read_bytes()
        self.assertNotIn("block", json.loads(pending))
        with self.assertRaisesRegex(RuntimeError, "Never resend"):
            self.invoke(True)
        with patch.object(self, "receipt", None), self.assertRaisesRegex(RuntimeError, "Not finalized"):
            self.invoke()
        with patch.dict(self.receipt, {"blockNumber": "0x2b"}), self.assertRaisesRegex(RuntimeError, "Not finalized"):
            self.invoke()
        with patch.object(self.nodes[1], "finalized", return_value=None), self.assertRaisesRegex(RuntimeError, "disagree"):
            self.invoke()
        self.assertEqual(self.journal.read_bytes(), pending)
        self.invoke()
        verified = json.loads(self.journal.read_text())
        self.assertEqual((verified["block"], verified["blockHash"], verified["tx"]), (42, BLOCK, TX))
        self.assertEqual(verified["paidWei"], str(1_200_000 * self.price))
        with self.assertRaisesRegex(RuntimeError, "Never resend"):
            self.invoke(True)
        self.assertEqual(self.sent, 1)
        self.node.sign.assert_called_once()
        self.nodes[1].sign.assert_not_called()

    def test_no_following_a_journal_link_or_sending_after_failed_persistence(self):
        self.journal.symlink_to(self.journal.with_name("absent"))
        with self.assertRaises(RuntimeError):
            self.invoke(True)
        self.node.sign.assert_not_called()
        self.journal.unlink()
        with patch.object(batch.base, "save", side_effect=OSError), self.assertRaises(OSError):
            self.invoke(True)
        self.assertEqual(self.sent, 0)


if __name__ == "__main__":
    unittest.main()

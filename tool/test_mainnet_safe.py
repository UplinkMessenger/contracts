"""Rehearse Safe appointment and activation entirely offline. No keystores, network or transactions."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

import mainnet_collectibles as launch
import mainnet_safe as safe
from test_mainnet_collectibles import FakeChain, addr, digest

SIGNATURES = ("11" * 64 + "1b") + ("22" * 64 + "1c")


class Fixture(FakeChain):
    def __init__(self, builds, args):
        super().__init__(builds, args)
        self.now = int(time.time())
        self.code.update({safe.SINGLETON: "0x03", safe.HANDLER: "0x04"})
        self.storage = {safe.HANDLER_SLOT: digest(safe.HANDLER), safe.GUARD_SLOT: digest(0)}
        self.getters[args.owner].update({
            "a619486e": digest(safe.SINGLETON),
            "ffa1ad74": digest(32) + launch.word(5) + "312e342e31".ljust(64, "0"),
            "cc2f8452" + launch.word(1) * 2: digest(64) + launch.word(1) + launch.word(0),
            "f698da25": safe.domain(args.owner),
            "affed0e0": digest(0),
        })
        self.simulation_result = digest(1)

    def roles(self, name, target, **fields):
        for k, v in fields.items():
            self.getters[target][self.builds[name]["methodIdentifiers"][k + "()"]] = digest(v)

    def prepare_execution(self, step, payload):
        self.pending = step, payload
        return digest(500 + self.charge), "fixture-only-payload"

    def __call__(self, method, *params):
        if method == "eth_getStorageAt":
            assert params[0] == self.args.owner and params[2] == {"blockHash": digest(42), "requireCanonical": True}
            return self.storage[params[1]]
        if method == "eth_getBlockByNumber":
            return {**super().__call__(method, *params), "timestamp": hex(self.now)}
        if method == "eth_call":
            data = params[0]["data"]
            if data.startswith("0x6a761202"):
                assert params[0]["from"] == self.args.deployer and params[0]["to"] == self.args.owner
                return self.simulation_result
            if data.startswith(("0xfaab9d39", "0x0f15f4c0")):
                assert params[0]["from"] == self.args.owner
                return "0x"
        if method == "eth_sendRawTransaction" and self.charge >= 2:
            assert params[0] == "fixture-only-payload"
            step, payload = self.pending
            txid = step["tx"]
            tx = {"hash": txid, "from": self.args.deployer, "to": self.args.owner, "blockHash": digest(42),
                  "input": payload, "chainId": "0x8f", "value": "0x0", "type": "0x2"}
            tx.update({k: hex(step[k]) for k in ("gas", "maxFeePerGas", "maxPriorityFeePerGas", "nonce")})
            self.transactions[txid] = tx
            event = {"address": self.args.owner, "topics": [safe.SUCCESS, step["digest"]], "data": digest(0)}
            self.receipts[txid] = {"transactionHash": txid, "status": "0x1", "from": self.args.deployer,
                                   "to": self.args.owner, "logs": [event], "blockHash": digest(42),
                                   "blockNumber": "0x2a"}
            if step["action"] == "appoint":
                self.roles(launch.DIRECTORY, self.directory, registrar=self.market, registrarNamed=1)
            else:
                self.roles(launch.MARKET, self.market, enabled=1, active=1, priorityStartsAt=self.now,
                           priorityEndsAt=self.now + 90 * 86400)
            self.getters[self.args.owner]["affed0e0"] = digest(step["safeNonce"] + 1)
            self.charge += 1
            if self.drop_reply:
                raise RuntimeError("reply lost")
            return txid
        return super().__call__(method, *params)


class SafeTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.builds = launch.artifacts()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        a = self.args = SimpleNamespace(owner=addr(101), guardian=addr(102), issuer=addr(103), deployer=addr(104),
                                        state=Path(tmp.name) / "state.json", max_gas=8_000_000, max_fee_gwei=200,
                                        broadcast=True, resume_tx=None, verify=False, members=[addr(i) for i in (10, 11, 12)])
        chain = self.chain = Fixture(self.builds, a)
        for _ in range(2):
            runner = launch.Launch(a, self.builds, chain)
            with redirect_stdout(StringIO()), patch.object(runner, "sign", chain.prepare):
                runner.run()
        a.max_gas = 500_000
        chain.estimate = 137_000
        chain.directory, chain.market = [s["address"] for s in runner.steps]
        self.calls = [safe.Call(action, a.owner, chain.directory, chain.market, i)
                      for i, action in enumerate(safe.ACTIONS)]
        chain.getters[a.owner].update({call.getter(): call.digest for call in self.calls})
        self.path = Path(str(a.state) + ".safe.json")
        original = safe.keccak
        codehashes = {"0x02": safe.PROXY_HASH, "0x03": safe.SINGLETON_HASH, "0x04": safe.HANDLER_HASH}
        hashes = patch.object(safe, "keccak", side_effect=lambda x: codehashes[x] if x in codehashes else original(x))
        hashes.start()
        self.addCleanup(hashes.stop)

    def run_cli(self, action="verify", broadcast=False):
        self.args.action = action
        self.args.broadcast = broadcast
        runner = safe.Safe(self.args, self.builds, self.chain)
        with redirect_stdout(StringIO()), patch.object(safe, "check_keys"), \
                patch.object(safe, "owner_signatures", return_value=SIGNATURES), \
                patch.object(runner, "sign_payer", self.chain.prepare_execution), \
                patch("builtins.input", return_value="AUTHORIZE " + action.upper()):
            runner.run()

    def test_exact_abi_and_domain_match_independent_cast_encoding(self):
        fields = "address,uint256,bytes,uint8,uint256,uint256,uint256,address,address"
        for call, expected in zip(self.calls, [launch.cast("calldata", "setRegistrar(address)", self.chain.market),
                                               launch.cast("calldata", "activate()")]):
            self.assertEqual("0x" + call.data, expected)
            args = (call.target, "0", expected, "0", "0", "0", "0", launch.ZERO, launch.ZERO)
            self.assertEqual("0x" + call.getter(), launch.cast("calldata", "getTransactionHash(" + fields + ",uint256)",
                                                               *args, str(call.nonce)))
            self.assertEqual(call.execute(SIGNATURES), launch.cast("calldata", "execTransaction(" + fields + ",bytes)",
                                                                   *args, "0x" + SIGNATURES))
            d_type = launch.cast("keccak", "EIP712Domain(uint256 chainId,address verifyingContract)")
            d = launch.cast("abi-encode", "d(bytes32,uint256,address)", d_type, "143", self.args.owner)
            self.assertEqual(safe.domain(self.args.owner), launch.cast("keccak", d))
            tx_type = launch.cast("keccak", "SafeTx(address to,uint256 value,bytes data,uint8 operation,"
                                  "uint256 safeTxGas,uint256 baseGas,uint256 gasPrice,address gasToken,"
                                  "address refundReceiver,uint256 nonce)")
            tx = launch.cast("abi-encode", "s(bytes32," + fields.replace("bytes,", "bytes32,") + ",uint256)",
                             tx_type, call.target, "0", launch.cast("keccak", expected), *args[3:], str(call.nonce))
            encoded = launch.cast("abi-encode", "--packed", "h(bytes2,bytes32,bytes32)", "0x1901",
                                  launch.cast("keccak", d), launch.cast("keccak", tx))
            self.assertEqual(call.digest, launch.cast("keccak", encoded))

    def test_two_separate_steps_verify_receipts_and_never_resend(self):
        self.run_cli()
        self.run_cli("appoint")
        self.assertFalse(self.path.exists())
        with self.assertRaisesRegex(RuntimeError, "appointment"):
            self.run_cli("activate", True)
        self.run_cli("appoint", True)
        self.run_cli("appoint", True)
        self.run_cli("activate")
        self.assertEqual(self.chain.charge, 3)
        self.run_cli("activate", True)
        self.run_cli("activate", True)
        self.run_cli()
        self.assertEqual(self.chain.charge, 4)
        self.assertEqual([s["action"] for s in json.loads(self.path.read_text())], list(safe.ACTIONS))
        self.assertNotIn(SIGNATURES, self.path.read_text())
        self.assertNotIn("fixture-only-payload", self.path.read_text())

    def test_recovery_after_missing_reply(self):
        self.chain.drop_reply = True
        with self.assertRaisesRegex(RuntimeError, "reply lost"):
            self.run_cli("appoint", True)
        self.run_cli()
        self.run_cli("appoint", True)
        self.assertEqual(self.chain.charge, 3)

    def test_rejects_wrong_members_or_suspicious_safe(self):
        with patch.object(self.args, "members", [addr(10), addr(11), addr(13)]), self.assertRaisesRegex(RuntimeError, "owners"):
            self.run_cli()
        for addr_ in (self.args.owner, safe.SINGLETON, safe.HANDLER, self.chain.market):
            with patch.dict(self.chain.code, {addr_: "0x99"}), self.assertRaises(RuntimeError):
                self.run_cli()
        for slot in (safe.GUARD_SLOT, safe.HANDLER_SLOT):
            with patch.dict(self.chain.storage, {slot: digest(1)}), self.assertRaisesRegex(RuntimeError, "guard"):
                self.run_cli()
        for selector in ("e75235b8", "a619486e", "ffa1ad74", "cc2f8452" + launch.word(1) * 2,
                         "f698da25", self.calls[0].getter()):
            with patch.dict(self.chain.getters[self.args.owner], {selector: digest(1)}), self.assertRaises(RuntimeError):
                self.run_cli("appoint", True)
        self.assertEqual(self.chain.charge, 2)

    def test_refuses_bad_simulation_gas_or_fee(self):
        for field, value, reason in [("estimate", 500_000, "gas"), ("base", 500 * launch.GWEI, "fees"),
                                     ("simulation_result", digest(0), "simulation")]:
            with patch.object(self.chain, field, value), self.assertRaisesRegex(RuntimeError, reason):
                self.run_cli("appoint", True)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.chain.charge, 2)

    def test_refuses_outer_success_when_inner_failed_or_wrong_event(self):
        self.run_cli("appoint", True)
        txid = digest(502)
        log = self.chain.receipts[txid]["logs"][0]
        for edits in ({"topics": [safe.FAILURE, self.calls[0].digest]}, {"topics": [safe.SUCCESS, digest(1)]},
                      {"data": digest(1)}, {"address": addr(42)}, {"removed": True}):
            with patch.dict(log, edits), self.assertRaisesRegex(RuntimeError, "execution"):
                self.run_cli()
        tx = self.chain.transactions[txid]
        for field, value in (("from", addr(42)), ("to", addr(42)), ("value", "0x1"), ("chainId", "0x1"),
                             ("nonce", "0x99"), ("gas", "0x1"), ("input", "0xff")):
            with patch.dict(tx, {field: value}), self.assertRaises(RuntimeError):
                self.run_cli()
        self.assertEqual(self.chain.charge, 3)

    def test_finalized_priority_must_match_inclusion_time_and_duration(self):
        self.run_cli("appoint", True)
        self.run_cli("activate", True)
        for field in ("priorityStartsAt", "priorityEndsAt", "active", "enabled"):
            selector = self.builds[launch.MARKET]["methodIdentifiers"][field + "()"]
            with patch.dict(self.chain.getters[self.chain.market], {selector: digest(0)}), self.assertRaisesRegex(RuntimeError, field):
                self.run_cli()

    def test_owner_signatures_are_checked_separately_and_sorted(self):
        self.args.signer = self.args.members[1::-1]
        self.args.owner_keystore = [Path("fake-one"), Path("fake-two")]
        with redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, "Terminal"):
            safe.check_keys(self.args, self.path)
        with patch.object(launch, "cast") as cast, redirect_stdout(StringIO()):
            cast.side_effect = ["0x" + "22" * 64 + "01", "", "0x" + "11" * 64 + "1b", ""]
            self.assertEqual(safe.owner_signatures(self.args, self.calls[0].digest), SIGNATURES)
            self.assertEqual([c.args[1] for c in cast.call_args_list], ["sign", "verify", "sign", "verify"])
            for i in (0, 2):
                self.assertEqual(cast.call_args_list[i].kwargs, {"terminal": True})
                self.assertIn("--no-hash", cast.call_args_list[i].args)
                self.assertNotIn("--password", cast.call_args_list[i].args)
                self.assertIn(self.args.signer[i // 2], cast.call_args_list[i + 1].args)


if __name__ == "__main__":
    main()

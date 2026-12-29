"""Offline deployment rehearsal. Fake RPC responses and public bytecode only."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

import mainnet_collectibles as tool


def addr(n):
    return "0x" + f"{n:040x}"


def digest(n):
    return "0x" + tool.word(n)


class FakeChain:
    def __init__(self, builds, args):
        self.builds, self.args = builds, args
        self.transactions = {}
        self.receipts = {}
        self.code = {tool.USDC: "0x01", args.owner: "0x02"}
        self.getters = {tool.USDC: {"313ce567": digest(6)},
                        args.owner: {"e75235b8": digest(2), "a0e67e2b": digest(32) + tool.word(3)
                                     + "".join(tool.word(i) for i in (10, 11, 12))}}
        self.chain = 143
        self.estimate = 4_500_000
        self.base = 80 * tool.GWEI
        self.charge = 0
        self.drop_reply = False

    def prepare(self, step):
        self.next = step
        return digest(500 + self.charge), "fake-signed-payload"

    def record(self, payload):
        assert payload == "fake-signed-payload"
        step = self.next
        identifier, address = step["contract"], step["address"]
        txid = step["tx"]
        directory = identifier == tool.DIRECTORY
        args = ((self.args.owner, self.args.guardian) if directory else
                (self.receipts[digest(500)]["contractAddress"], self.args.issuer, self.args.deployer))
        artifact = self.builds[identifier]
        init = artifact["bytecode"]["object"] + "".join(map(tool.word, args))
        self.transactions[txid] = {
            **{k: hex(step[k]) for k in ("nonce", "gas", "maxFeePerGas", "maxPriorityFeePerGas")},
            "hash": txid, "chainId": "0x8f", "type": "0x2", "to": None,
            "input": init, "from": self.args.deployer, "blockHash": digest(42), "value": "0x0",
        }
        self.receipts[txid] = {"transactionHash": txid, "blockHash": digest(42), "blockNumber": "0x2a",
                               "from": self.args.deployer, "contractAddress": address, "status": "0x1"}
        self.code[address] = artifact["deployedBytecode"]["object"]
        fields = ({"owner": self.args.owner, "guardian": self.args.guardian}
                  if directory else {"directory": args[0], "treasury": args[2], "signer": args[1],
                                     "usdc": tool.USDC, "PRIORITY": 90 * 86400, "MINT_PRICE": 10**18,
                                     "SALE_FEE_BPS": 300, "MIN_SALE_PRICE": 34})
        self.getters[address] = {artifact["methodIdentifiers"][k + "()"]: digest(v) for k, v in fields.items()}
        self.charge += 1
        if self.drop_reply:
            raise RuntimeError("lost acknowledgement")
        return txid

    def __call__(self, method, *params):
        if method == "eth_chainId":
            return hex(self.chain)
        if method == "eth_getBlockByNumber":
            return {"timestamp": hex(int(time.time())), "number": "0x2a", "hash": digest(42),
                    "baseFeePerGas": hex(self.base)}
        if method == "eth_getCode":
            return self.code.get(params[0], "0x")
        if method == "eth_call":
            request = params[0]
            if "to" in request:
                return self.getters[request["to"]].get(request["data"][2:], digest(0))
            name = list(self.builds)[self.charge]
            return self.builds[name]["deployedBytecode"]["object"]
        if method == "eth_getTransactionCount":
            return hex(self.charge)
        if method == "eth_estimateGas":
            return hex(self.estimate)
        if method == "eth_maxPriorityFeePerGas":
            return hex(tool.GWEI)
        if method == "eth_getBalance":
            return hex(10**19)
        if method == "eth_sendRawTransaction":
            return self.record(params[0])
        if method == "eth_getTransactionReceipt":
            return self.receipts.get(params[0])
        if method == "eth_getTransactionByHash":
            return self.transactions.get(params[0])
        raise AssertionError(method)


class LaunchTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.builds = tool.artifacts()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.args = SimpleNamespace(owner=addr(101), guardian=addr(102), issuer=addr(103), deployer=addr(104),
                                    state=Path(tmp.name) / "state.json", max_gas=8_000_000, max_fee_gwei=200,
                                    broadcast=False, resume_tx=None, verify=False)
        self.chain = FakeChain(self.builds, self.args)

    def run_cli(self, broadcast=False):
        self.args.broadcast = broadcast
        runner = tool.Launch(self.args, self.builds, self.chain)
        with patch.object(runner, "sign", self.chain.prepare), redirect_stdout(StringIO()):
            runner.run()

    def test_preflight_then_two_deliberate_invocations(self):
        self.run_cli()
        self.assertFalse(self.args.state.exists())
        self.assertEqual(self.chain.charge, 0)
        self.run_cli(True)
        self.assertEqual(self.chain.charge, 1)
        self.run_cli()
        self.assertEqual(self.chain.charge, 1)
        self.run_cli(True)
        self.assertEqual(self.chain.charge, 2)
        self.args.verify = True
        self.run_cli()
        self.assertEqual(self.chain.charge, 2)
        self.assertNotIn("fake-signed-payload", self.args.state.read_text())

    def test_interrupted_step_recovers_by_hash(self):
        self.chain.drop_reply = True
        with self.assertRaisesRegex(RuntimeError, "lost acknowledgement"):
            self.run_cli(True)
        self.assertEqual(self.chain.charge, 1)
        self.args.resume_tx = digest(500)
        self.run_cli()
        self.assertEqual(self.chain.charge, 1)
        self.assertIn('"block": 42', self.args.state.read_text())

    def test_refuses_conflicting_chain_roles_threshold_and_gas(self):
        self.chain.chain = 10143
        with self.assertRaisesRegex(RuntimeError, "Wrong chain"):
            self.run_cli(True)
        self.chain.chain = 143
        self.chain.getters[self.args.owner]["e75235b8"] = digest(1)
        with self.assertRaisesRegex(RuntimeError, "threshold"):
            self.run_cli(True)
        self.chain.getters[self.args.owner]["e75235b8"] = digest(2)
        self.chain.estimate = self.args.max_gas
        with self.assertRaisesRegex(RuntimeError, "gas cap"):
            self.run_cli(True)
        self.chain.estimate = 3_000_000
        self.chain.base = self.args.max_fee_gwei * tool.GWEI
        with self.assertRaisesRegex(RuntimeError, "fees"):
            self.run_cli(True)
        self.args.issuer = self.args.deployer
        with self.assertRaisesRegex(RuntimeError, "must differ"):
            self.run_cli(True)
        self.assertEqual(self.chain.charge, 0)

    def test_receipt_and_signed_creation_fields_are_checked(self):
        self.run_cli(True)
        tx = self.chain.transactions[digest(500)]
        for key, value in (("input", "0x"), ("from", addr(999)), ("value", "0x1"),
                           ("nonce", "0x9"), ("chainId", "0x1"), ("to", addr(999)),
                           ("maxFeePerGas", "0x0"), ("gas", "0x0")):
            with self.subTest(key=key), patch.dict(tx, {key: value}), self.assertRaises(RuntimeError):
                self.run_cli(True)
        with patch.dict(self.chain.receipts[digest(500)], {"status": "0x0"}), self.assertRaises(RuntimeError):
            self.run_cli(True)
        self.assertEqual(self.chain.charge, 1)

    def test_runtime_and_disabled_activation_must_match(self):
        self.run_cli(True)
        self.run_cli(True)
        target = self.chain.receipts[digest(501)]["contractAddress"]
        with patch.dict(self.chain.code, {target: "0x1234"}), self.assertRaises(RuntimeError):
            self.run_cli()
        art = self.builds[tool.MARKET]
        for field in ("enabled", "active", "priorityStartsAt", "priorityEndsAt", "signer", "treasury"):
            selector = art["methodIdentifiers"][field + "()"]
            with patch.dict(self.chain.getters[target], {selector: digest(1)}), self.assertRaises(RuntimeError):
                self.run_cli()
        self.assertEqual(self.chain.charge, 2)

    def test_explicit_signing_path_requires_tty_and_checks_decoded_sender(self):
        runner = tool.Launch(self.args, self.builds, self.chain)
        with redirect_stdout(StringIO()):
            runner.network()
            step = runner.plan()
            with self.assertRaisesRegex(RuntimeError, "Terminal"):
                runner.sign(step)
        with patch("builtins.input", return_value="DEPLOY " + step["contract"]), \
                patch.object(tool.sys.stdin, "isatty", return_value=True), \
                patch.object(tool.sys.stdout, "isatty", return_value=True), \
                patch.object(tool.sys.stderr, "isatty", return_value=True), \
                patch.object(tool, "cast") as cast:
            # This ordinary public source file is never opened. Cast is stubbed.
            self.args.keystore = Path(__file__)
            tx = {k: hex(step[k]) for k in ("nonce", "maxFeePerGas", "maxPriorityFeePerGas", "gas")}
            tx.update(type="0x2", chainId="0x8f", value="0x0", to=None, input=runner.init(step["contract"]),
                      signer=addr(999), hash=digest(500))
            cast.side_effect = ["synthetic", tool.json.dumps({"data": tx})]
            with self.assertRaisesRegex(RuntimeError, "sender"):
                runner.sign(step)
            self.assertNotIn("--password", cast.call_args_list[0].args)
            self.assertEqual(cast.call_args_list[1].kwargs, {"data": "synthetic"})
        self.assertEqual(self.chain.charge, 0)


if __name__ == "__main__":
    main()

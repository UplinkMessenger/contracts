"""Offline checks for the read-only Monad batch gas probe."""

import unittest
from unittest.mock import Mock, patch

import simulate_batch_gas as probe


def node(chain=143, height=147, block_hash="0x11", timestamp=1000):
    def rpc(method, *args):
        if method == "eth_chainId":
            return hex(chain)
        if method == "eth_getBlockByNumber":
            return {"number": hex(height) if args[0] == "finalized" else args[0],
                    "hash": block_hash, "timestamp": hex(timestamp)}
        raise AssertionError(method)
    return rpc


PAYER = "0x" + "07" * 20
ISSUER = "0x" + "08" * 20


class SimulationTest(unittest.TestCase):
    def test_rpc_cannot_send_or_sign(self):
        rpc = probe.ReadOnly(probe.HOSTS[0])
        with patch.object(probe.Rpc, "__call__") as network:
            for action in ("eth_sendRawTransaction", "eth_sendTransaction", "eth_signTypedData_v4",
                           "personal_sign", "anvil_setCode"):
                with self.assertRaisesRegex(RuntimeError, "Read-only"):
                    rpc(action, {})
            for action in ("eth_call", "eth_estimateGas"):
                with self.assertRaisesRegex(RuntimeError, "overrides"):
                    rpc(action, {"to": probe.HELPER}, "latest")
            network.assert_not_called()

    @patch("time.time", return_value=1002)
    def test_common_finalized_anchor_only(self, _):
        self.assertEqual(probe.anchor([node(), node(height=145)]), ("0x91", "0x11", 1000))
        for pair in ([node(), node(chain=10143)], [node(), node(block_hash="0x22")],
                     [node(timestamp=500), node(timestamp=500)], [node()]):
            with self.assertRaises(RuntimeError):
                probe.anchor(pair)

    def test_only_simulated_issuer_can_authorize(self):
        for role in (probe.ISSUER.upper(), probe.COLLECTION, probe.HELPER, probe.ZERO, PAYER):
            with self.assertRaises(RuntimeError):
                probe.overrides(PAYER, role, "0xab")
        state = probe.overrides(PAYER, ISSUER, "0xab")
        self.assertEqual(set(state), {probe.COLLECTION, probe.HELPER, PAYER})
        self.assertEqual(state[probe.COLLECTION], {"stateDiff": {"0x" + probe.word(9): "0x" + probe.word(ISSUER)}})
        self.assertEqual(state[probe.HELPER]["code"], "0xab")
        self.assertEqual(int(state[PAYER]["balance"], 16), 100 * 10**18)
        ignored = Mock(return_value="0x" + probe.word(probe.ISSUER))
        with self.assertRaisesRegex(RuntimeError, "override"):
            probe.check_overrides(ignored, "0x91", state, ISSUER)

    def test_padded_quotes_and_rounding(self):
        prices = [102_000_000_000, 101_000_000_000]
        for n, gas, padded in [(1, 665472, 732020), (2, 1132035, 1245239), (3, 1607060, 1767766),
                               (50, 23745803, 26120384)]:
            self.assertEqual(probe.wallet(n, [gas - 1, gas], prices), (padded, 112_200_000_000))
        self.assertEqual(probe.wallet(1, [665472] * 2, [102_000_000_001] * 2)[1], 112_200_000_002)

    def test_out_of_range_before_or_after_padding(self):
        prices = [102_000_000_000] * 2
        for estimates, fees in [([564999, 660000], prices), ([800001, 665472], prices),
                                ([665472] * 2, [0, prices[0]]), ([665472] * 2, [235_000_000_000] * 2)]:
            with self.assertRaises(RuntimeError):
                probe.wallet(1, estimates, fees)

    def test_successful_call_must_deliver_expected_count_on_both_nodes(self):
        full = Mock(return_value="0x" + probe.word(3))
        partial = Mock(return_value="0x" + probe.word(2))
        state = probe.overrides(PAYER, ISSUER, "0xab")
        with self.assertRaisesRegex(RuntimeError, "Expected 3 delivered"):
            probe.execute([full, partial], {}, "0x91", state, 1750000, 3)
        probe.execute([partial], {}, "0x91", state, 1750000, 2)
        partial.assert_called_with("eth_call", {"gas": hex(1750000)}, "0x91", state)

    def test_constructor_uses_zero_value_and_existing_collection_only(self):
        obj = {"bytecode": {"object": "0x4567"}, "deployedBytecode": {"object": "0x5678"}}
        artifacts = {k: obj for k in (probe.MARKET, probe.DIRECTORY, probe.BATCH)}
        r = Mock(side_effect=["0x5678", "0x5678", "0x0", "0x", "0x" + probe.word(probe.ISSUER),
                              "0x200000", "0x5678"])
        pins = {k: probe.data_hash("0x5678") for k in (probe.MARKET, probe.DIRECTORY)}
        with patch.dict(probe.RUNTIME, pins), patch.object(probe, "verify_immutables") as verify:
            self.assertEqual(probe.deployment(r, "0x91", artifacts), (0x200000, "0x5678"))
        verify.assert_called_once_with(obj, "0x5678", probe.HELPER)
        init = {"from": probe.SENDER, "value": "0x0", "data": "0x4567" + probe.word(probe.COLLECTION)}
        r.assert_any_call("eth_estimateGas", init, "0x91")
        r.assert_called_with("eth_call", {**init, "gas": "0x200000"}, "0x91")
        with self.assertRaisesRegex(RuntimeError, "immutables"):
            probe.deployment(Mock(return_value="0x5678"), "0x91", artifacts)


if __name__ == "__main__":
    unittest.main()

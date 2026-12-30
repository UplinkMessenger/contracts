"""Offline regression checks for the replacement bridge and paired sale."""
import json
import unittest
from pathlib import Path

import mainnet_stardust_bridge65 as bridge
import mainnet_stardust_reserve as reserve
import stardust_switch as switch

ROOT = Path(__file__).resolve().parents[1]
RECEIPTS = json.loads((ROOT / "deployments/stardust-replacement-mainnet.json").read_text())


class TestRotation(unittest.TestCase):
    def test_safe_actions_match_finalized_receipts(self):
        for name in ("proposeMinter", "clearOutgoingLimit"):
            row = RECEIPTS[name]
            call = switch.SwitchCall(row["action"], row["safeNonce"])
            self.assertEqual(call.digest, row["digest"])
            self.assertEqual(call.target, switch.p.TOKEN if row["safeNonce"] == 11 else switch.p.BRIDGE)
            with self.assertRaises(RuntimeError):
                switch.SwitchCall(row["action"], row["safeNonce"] + 1)
        self.assertEqual(RECEIPTS["proposeMinter"]["timestamp"] + switch.p.DELAY, RECEIPTS["earliestAcceptance"])

    def test_finalized_bridge_terms(self):
        receipt = RECEIPTS["bridge"]
        for name, value in bridge.PARAMS.items():
            self.assertEqual(receipt[name], value)
        self.assertEqual(bridge.LIMIT, 13 * bridge.MAX_CLAIM)
        self.assertEqual(reserve.LIMIT, 3 * bridge.MAX_CLAIM)
        self.assertEqual(reserve.PARAMS["bridge"], receipt["address"])

    def test_unreviewed_deployment_or_fee_change(self):
        for module in (bridge, reserve):
            step = dict(module.PARAMS, gas=module.GAS, maxFeePerGas=module.prior.MAX_PRICE, maxPriorityFeePerGas=0)
            module.validate(step)
            for field, invalid in (("nonce", 0), ("gas", module.GAS + 1), ("gas", 0), ("maxFeePerGas", 0),
                                   ("maxPriorityFeePerGas", 3 * module.base.GWEI), ("chain", 1),
                                   ("dailyLimitBaseUnits", "0"), ("codeHash", "0x")):
                with self.subTest(module=module.NAME, field=field), self.assertRaises(RuntimeError):
                    module.validate({**step, field: invalid})

    def test_create_simulation_checks_immutable_addresses(self):
        refs = {"1": [{"start": i, "length": 32} for i in (0, 32)], "2": [{"start": 64, "length": 32}]}
        obj = {"deployedBytecode": {"immutableReferences": refs}}
        b, s = reserve.word(bridge.TARGET), reserve.word(reserve.CHILD)
        reserve.verify_links(obj, "0x" + b + b + s)
        for code in (b + b + b, b + s + s, b + b + reserve.word(1)):
            with self.assertRaises(RuntimeError):
                reserve.verify_links(obj, "0x" + code)


if __name__ == "__main__":
    unittest.main()

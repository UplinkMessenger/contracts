"""Offline checks for the one-shot deployment, value transfer and Safe action."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from subprocess import CompletedProcess

import mainnet_stardust_registrar as reg


class RegistrarTest(unittest.TestCase):
    def test_manual_retry_only_for_local_signing(self):
        failed = CompletedProcess([], 1, stdout="")
        ok = CompletedProcess([], 0, stdout="signed")
        for command in [("mktx",), ("wallet", "sign")]:
            with patch.object(reg.base.subprocess, "run", side_effect=[failed, failed, ok]) as run:
                self.assertEqual(reg.cast(*command, "--keystore", "fixture", terminal=True, attempts=3), "signed")
                self.assertEqual(run.call_count, 3)
                self.assertTrue(all(call.kwargs["input"] is None for call in run.call_args_list))
            with patch.object(reg.base.subprocess, "run", return_value=failed) as run:
                with self.assertRaises(RuntimeError):
                    reg.cast(*command, "--keystore", "fixture", terminal=True, attempts=3)
                self.assertEqual(run.call_count, 3)
            with patch.object(reg.base.subprocess, "run", return_value=ok) as run:
                reg.cast(*command, "--keystore", "fixture", terminal=True, attempts=3)
                self.assertEqual(run.call_count, 1)
        with patch.object(reg.base.subprocess, "run") as run:
            with self.assertRaises(RuntimeError):
                reg.cast("send", "--keystore", "fixture", terminal=True, attempts=3)
            run.assert_not_called()

    def test_economic_terms_and_creation(self):
        obj = reg.build()
        self.assertEqual(reg.data_hash(reg.creation(obj)), reg.INPUT_HASH)
        self.assertEqual(reg.RESERVE, 5_250_000_000_000_000_000)
        self.assertEqual((reg.LIMIT, reg.CREDIT), (300, 50_000_000_000_000_000))
        self.assertEqual(reg.cast('compute-address', reg.TREASURY, '--nonce', str(reg.NONCE)).lower(), reg.TARGET)
        self.assertEqual(reg.bounded_gas(4232250, reg.GAS), reg.GAS)
        with self.assertRaises(RuntimeError):
            reg.bounded_gas(4232251, reg.GAS)
        self.assertEqual(obj["methodIdentifiers"]["unpause()"], reg.UNPAUSE)
        self.assertEqual("0x" + obj["methodIdentifiers"]["fund()"], reg.FUND)
        self.assertTrue(all(len(x) == 42 for x in [reg.TOKEN, reg.TARGET, reg.PAYER, reg.TREASURY, reg.SAFE]))
        saved = json.loads((reg.base.ROOT / "deployments/stardust-mainnet.json").read_text())
        self.assertEqual(saved["bridge"]["address"].lower(), reg.TOKEN_WORDS["07546172"])
        self.assertEqual(saved["token"]["address"].lower(), reg.TOKEN)
        self.assertEqual(saved["deployer"].lower(), reg.TREASURY)
        self.assertEqual(saved["payer"].lower(), reg.PAYER)

    def test_safe_only_unpauses_the_new_companion(self):
        op = reg.Unpause()
        self.assertEqual(op.digest, "0xcd9e1734fb2c23124447417847dc21632f7467164b435477c539740ce6204f44")
        self.assertEqual(op.nonce, 4)
        expected = reg.cast("calldata",
                            "getTransactionHash(address,uint256,bytes,uint8,uint256,uint256,uint256,address,address,uint256)",
                            reg.TARGET, "0", "0x3f4ba83a", "0", "0", "0", "0", reg.base.ZERO, reg.base.ZERO, "4")
        self.assertEqual(expected, "0x" + op.getter())
        self.assertEqual(op.execute("01" * 130), reg.cast(
            "calldata", "execTransaction(address,uint256,bytes,uint8,uint256,uint256,uint256,address,address,bytes)",
            reg.TARGET, "0", "0x3f4ba83a", "0", "0", "0", "0", reg.base.ZERO, reg.base.ZERO, "0x" + "01" * 130))

    def test_reserve_only_by_verified_fund_call(self):
        step = dict(gas=37000, maxFeePerGas=reg.MAX_PRICE, maxPriorityFeePerGas=2000000000, nonce=27)
        tx = {k: hex(v) for k, v in step.items()}
        tx.update(chainId="0x8f", type="0x2", value=hex(reg.RESERVE), to=reg.TARGET, signer=reg.TREASURY, input=reg.FUND)
        reg.check_fund(step, tx)
        for field, bad in dict(to=reg.TREASURY, signer=reg.PAYER, chainId="0x1", type="0x1",
                               input="0x", nonce="0x1a", value=hex(reg.RESERVE+1), gas="0x400000",
                               maxFeePerGas="0x1", accessList=[{}]).items():
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                reg.check_fund(step, {**tx, field: bad})

    def test_never_rebroadcast_or_send_changed_terms(self):
        raw = "0x1234"
        signed = (reg.keccak(raw), raw)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "step.json"
            with self.assertRaisesRegex(RuntimeError, "Changed terms"):
                reg.submit([None, None], path, {"nonce": 1}, signed, lambda n: {"nonce": 2})
            self.assertFalse(path.exists())
            path.write_text("{}")
            with self.assertRaisesRegex(RuntimeError, "Already recorded"):
                reg.submit([None, None], path, {}, signed, lambda n: {})
            self.assertEqual(path.read_text(), "{}")


if __name__ == "__main__":
    unittest.main()

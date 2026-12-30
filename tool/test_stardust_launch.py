import unittest
from types import SimpleNamespace
from stardust_launch import RoleCall, PAYER, Live, both, cast, DEPLOYER, SAFE

TOKEN, BRIDGE = ("0x" + c * 40 for c in "ab")


class StardustLaunchTests(unittest.TestCase):
    def test_only_zero_value_role_calls_match_standard_abi(self):
        cases = [("minter", "setMinter(address)", BRIDGE), ("spender", "setSpender(address)", PAYER)]
        for action, method, role in cases:
            call = RoleCall(action, TOKEN, BRIDGE, 9)
            data = cast("calldata", method, role)
            self.assertEqual("0x" + call.data, data)
            zero = "0x" + "0" * 40
            args = [TOKEN, "0", data, "0", "0", "0", "0", zero, zero]
            header = "address,uint256,bytes,uint8,uint256,uint256,uint256,address,address"
            self.assertEqual("0x"+call.getter(), cast("calldata", "getTransactionHash("+header+",uint256)", *args, "9"))
            sigs = "11" * 130
            self.assertEqual(call.execute(sigs), cast("calldata", "execTransaction("+header+",bytes)", *args, "0x"+sigs))
            self.assertNotEqual(call.digest, RoleCall(action, TOKEN, BRIDGE, 10).digest)
            with self.assertRaises(RuntimeError):
                call.execute("11"*65)
        for action in ("register", "withdraw", "activate"):
            with self.assertRaises(RuntimeError):
                RoleCall(action, TOKEN, BRIDGE, 9)
        with self.assertRaises(RuntimeError):
            RoleCall("minter", TOKEN, TOKEN, 9)

    def test_provider_disagreement_or_nonce_gap_aborts(self):
        with self.assertRaisesRegex(RuntimeError, "disagree"):
            both(lambda nonce: nonce, [3, 4])
        args = SimpleNamespace(members=[], deployer=DEPLOYER)
        client = Live(args, {}, {}, None, {"steps": [], "safeNonce": 8, "nonce": 5})
        self.assertEqual(client.safe, SAFE)
        client.identify = lambda: (8, 5)
        self.assertEqual(client.verify(), [])
        for wrong in [(9, 5), (8, 6), (8, 4)]:
            client.identify = lambda: wrong
            with self.assertRaisesRegex(RuntimeError, "nonce"):
                client.verify()

    def test_no_journal_replay_if_creation_has_no_receipt(self):
        args = SimpleNamespace(members=[], deployer=DEPLOYER)
        step = dict(nonce=5, address=TOKEN, contract="StardustMainnet", tx="0x"+"11"*32)
        def rpc(method, tx):
            self.assertEqual(method, "eth_getTransactionReceipt")
            self.assertEqual(tx, step["tx"])
            return None
        client = Live(args, {}, {}, rpc, {"steps": [step], "safeNonce": 8, "nonce": 5})
        client.token, client.bridge = TOKEN, BRIDGE
        client.identify = lambda: (8, 6)
        with self.assertRaisesRegex(RuntimeError, "Do not resend"):
            client.verify()

import unittest
from unittest.mock import patch
import mainnet_stardust_sale as sale


class TestSale(unittest.TestCase):
    def test_zero_value_creation_terms(self):
        obj = {"bytecode": {"object": "0x610101"}}
        data = sale.creation(obj)
        self.assertEqual(data, "0x610101" + sale.word(sale.TREASURY) + sale.word(2000) + sale.word(2_000_000 * 10**18))
        self.assertEqual(sale.base.cast("compute-address", sale.TREASURY, "--nonce", str(sale.NONCE)).lower(), sale.TARGET)

    def test_reject_changed_sale_or_cost(self):
        good = {**sale.PARAMS, "gas": 2470265, "maxFeePerGas": sale.prior.MAX_PRICE, "maxPriorityFeePerGas": 2_000_000_000}
        sale.validate(good)
        for key, value in dict(gas=sale.GAS + 1, maxFeePerGas=sale.prior.MAX_PRICE+1,
                               maxPriorityFeePerGas=2_000_000_001, address=sale.TREASURY,
                               owner=sale.TREASURY, treasury=sale.SAFE, rate=2001, nonce=30,
                               codeHash="0x00", chain=10143).items():
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                sale.validate(dict(good, **{key: value}))

    def test_no_resubmit_on_timeout(self):
        rpc = sale.Rpc(sale.ENDPOINTS[0])
        with patch.object(sale.base.Rpc, "__call__", side_effect=TimeoutError()) as send:
            with self.assertRaises(TimeoutError):
                rpc("eth_sendRawTransaction", "test")
            self.assertEqual(send.call_count, 1)

    def test_cannot_replay_other_create(self):
        node = object.__new__(sale.Sale)
        node.builds = {sale.NAME: {"bytecode": {"object": "0x60"}}}
        node.args = type("Args", (), {"deployer": sale.TREASURY})()
        step = dict(contract=sale.NAME, nonce=sale.NONCE, gas=2470265, maxFeePerGas=sale.prior.MAX_PRICE,
                    maxPriorityFeePerGas=2_000_000_000)
        tx = {k: hex(v) for k, v in step.items() if k != "contract"}
        tx.update(signer=sale.TREASURY, to=None, input=node.init(sale.NAME),
                  type="0x2", value="0x0", chainId="0x8f", hash="0x" + "11"*32)
        node.check_tx(step, tx)
        for key, value in dict(to=sale.SAFE, signer=sale.SAFE, input="0x", value="0x1", chainId="0x1").items():
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                node.check_tx(step, dict(tx, **{key: value}))

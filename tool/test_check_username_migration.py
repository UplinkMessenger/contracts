"""Offline rehearsal with synthetic public RPC results. No keys, signing or network."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

import check_username_migration as migration


def word(value):
    return "0x" + f"{value:064x}"


def address(value):
    return "0x" + f"{value:040x}"


def transfer(key, src, dst, index, tx=1):
    return dict(address=migration.COLLECTION, blockNumber="0x2a", blockHash=word(42),
                transactionHash=word(tx), logIndex=hex(index), removed=False, data="0x",
                topics=[migration.TRANSFER, word(src), word(dst), word(key)])


def token(owner, epoch, identity=0, sale=0):
    # Eight ABI words from lookup, including bytes16 identity padded on the right.
    terms = (int(migration.USDC, 16), sale, 1001) if sale else (0, 0, 0)
    values = (owner, identity << 128, epoch, epoch + bool(sale), 0, *terms)
    return dict(lookup="0x" + "".join(f"{v:064x}" for v in values), ownerOf=word(owner),
                holderOf=migration.EMPTY_HOLDER, mintNonce=word(1), bindingNonce=word(epoch - 1 + bool(identity)))


class InventoryTest(TestCase):
    def setUp(self):
        self.a, self.b = word(7)[2:], word(8)[2:]
        self.state = dict(migration.PINS, height=42, hash=word(42), timestamp=1000, priorityStartsAt=800,
                          priorityEndsAt=800 + 90 * 86400, tokens={}, **{"from": 20})
        self.state["tokens"][self.a] = token(1, 1, identity=3, sale=100)
        self.state["tokens"][self.b] = token(2, 2)
        self.log = [transfer(7, 0, 1, 3), transfer(8, 0, 5, 5, 2), transfer(8, 5, 2, 9, 2)]
        self.relay = {k: self.state[k] for k in ["from", "height", "hash", "collection", "directory"]}
        self.relay.update(keys=[self.a], issued=[self.a, self.b])
        self.options = dict(block_hash=word(42), first_block=20, count=2, companion=address(5))

    def check(self):
        return migration.reconcile(self.state, self.log, self.relay, **self.options)

    def test_existing_and_new_gift(self):
        self.assertEqual(self.check(), "2 issued, 1 bound, 1 listed at block 42")
        # A checkpoint may have more lookups waiting than confirmed bindings.
        self.relay["keys"].append(self.b)
        self.check()
        # A later normal transfer advances ownership, epoch, revision and binding nonce.
        self.log.append(transfer(8, 2, 4, 10, 3))
        self.state["tokens"][self.b] = token(4, 3)
        self.check()

    def test_empty_only_when_independently_confirmed(self):
        self.relay.update(keys=[], issued=[])
        self.state["tokens"].clear()
        self.log.clear()
        with self.assertRaisesRegex(ValueError, "mint count"):
            self.check()
        self.options.update(count=0)
        self.assertEqual(self.check(), "0 issued, 0 bound, 0 listed at block 42")

    def test_missing_or_extra_issued_key_duplicate_or_missing_binding_candidate(self):
        for field, wrong in (("issued", [self.a]), ("issued", [self.a, self.b, self.b]),
                             ("issued", [self.a, self.b, word(123)[2:]]), ("keys", []),
                             ("keys", [self.a, word(123)[2:]])):
            with self.subTest(field=field), self.assertRaises(ValueError):
                migration.reconcile(self.state, self.log, dict(self.relay, **{field: wrong}), **self.options)

    def test_wrong_network_roles_terms_and_anchor(self):
        for field, bad in dict(chainId=10143, active=1, pendingRegistrar=address(8), registrar=address(9),
                               directory=migration.COLLECTION, pendingSigner=address(1), signer=address(3),
                               mintPriceWei="1", saleFeeBps=100, priorityEndsAt=700, height=43, hash=word(41)).items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                migration.reconcile(dict(self.state, **{field: bad}), self.log, self.relay, **self.options)
        for field, bad in dict(block_hash=word(43), first_block=22, count=3, companion=migration.DIRECTORY).items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                migration.reconcile(self.state, self.log, self.relay, **dict(self.options, **{field: bad}))

    def test_missing_events_fork_and_transfer_outside_delivery_transaction(self):
        a, b, c = self.log
        for log in ([a, b], [a, c], [a, b, c, c], [a, c, b], [a, b, dict(c, removed=True)],
                    [a, b, dict(c, blockHash=word(17))], [a, b, dict(c, transactionHash=word(4))],
                    [a, dict(b, address=address(77)), c], [a, b, transfer(8, 0, 2, 8)],
                    [a, b, transfer(8, 5, 0, 9, 2)], [a, b, c, transfer(8, 2, 5, 10)]):
            with self.subTest(index=len(log)), self.assertRaises(ValueError):
                migration.reconcile(self.state, log, self.relay, **self.options)

    def test_duplicate_claim_stale_epoch_bad_sale_and_nonce(self):
        row = self.state["tokens"][self.a]
        for modification in (dict(ownerOf=word(2)), dict(holderOf="0x"), dict(bindingNonce=word(0)),
                             dict(mintNonce=word(0)), dict(lookup="0x"), token(1, 2), token(1, 1, sale=33),
                             token(2, 1)):
            self.state["tokens"][self.a] = dict(row, **modification)
            with self.assertRaises(ValueError):
                self.check()
        self.state["tokens"][self.a] = row
        self.state["timestamp"] = 1001
        with self.assertRaisesRegex(ValueError, "listing"):
            self.check()

    def test_cli_compares_restored_state_without_mutation_or_private_output(self):
        with TemporaryDirectory() as folder:
            args = []
            for name, content in [("snapshot", self.state), ("transfers", self.log), ("checkpoint", self.relay)]:
                file = Path(folder, name)
                file.write_text(json.dumps(content))
                args.append(str(file))
            copy = Path(folder, "restored")
            copy.write_text(json.dumps(self.state, indent=1))
            args.extend(["--restored", str(copy), "--block-hash", word(42), "--first-block", "20",
                         "--mint-count", "2", "--companion", address(5)])
            initial = {p: p.read_bytes() for p in Path(folder).iterdir()}
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(migration.main(args), 0)
                self.assertEqual({p: p.read_bytes() for p in Path(folder).iterdir()}, initial)
                self.state["tokens"][self.a]["bindingNonce"] = word(2)
                copy.write_text(json.dumps(self.state))
                self.assertEqual(migration.main(args), 1)
                copy.write_text('{"secret-example": 1, "secret-example": 2}')
                self.assertEqual(migration.main(args), 1)
                copy.write_text('{"fake": NaN}')
                self.assertEqual(migration.main(args), 1)
            self.assertNotIn("secret-example", err.getvalue())
            self.assertNotIn(word(42), out.getvalue())


if __name__ == "__main__":
    main()

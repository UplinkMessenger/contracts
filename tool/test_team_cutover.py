import hashlib
import json
import unittest
from unittest.mock import patch

import team_cutover as cut


class RosterChecks(unittest.TestCase):
    def test_original_block_and_latest_reviewers_must_agree(self):
        def rpc(method, *args):
            if method == "eth_chainId":
                return hex(10143)
            if method == "eth_getBlockByNumber":
                self.assertEqual(args, (hex(cut.SOURCE_BLOCK), False))
                return {"hash": cut.BLOCK_HASH}
            self.assertEqual((method, args[0]["to"]), ("eth_call", cut.SOURCE))
            return cut.roster(10143) if args[1] == hex(cut.SOURCE_BLOCK) else current
        current = cut.roster(10143)
        cut.check_source(rpc)
        current = current[:-1] + "0"
        with self.assertRaisesRegex(RuntimeError, "membership"):
            cut.check_source(rpc)

    def test_mainnet_checks_finalized_code_owner_and_roster(self):
        def rpc(method, *args):
            if method == "eth_chainId":
                return hex(143)
            self.assertEqual(args[-1], "finalized")
            if method == "eth_getCode":
                self.assertEqual(args[0], cut.TEAM)
                return code
            self.assertEqual(args[0]["to"], cut.TEAM)
            return answers[args[0]["data"]]
        code = "0x1234"
        answers = {"0x8da5cb5b": "0x" + cut.word(cut.SAFE), "0xa5de3619": cut.roster(143)}
        with patch.object(cut, "RUNTIME", cut.data_hash(code)):
            cut.check_target(rpc)
            for key in answers:
                with patch.dict(answers, {key: cut.roster(10143)}), self.assertRaises(RuntimeError):
                    cut.check_target(rpc)
            code = "0xabcd"
            with self.assertRaisesRegex(RuntimeError, "bytecode"):
                cut.check_target(rpc)

    def test_changed_listing_revocation_or_retirement_stops_cutover(self):
        approval = {"plugin": "example", "version": "2", "sha256": "ab" * 32, "sig": "signed"}
        raw = json.dumps({"approvals": [approval]}).encode()
        listing = {"id": "example", "version": "2", "sha256": approval["sha256"], "approval": approval}
        catalog = {"plugins": [listing]}
        empty = {"revoked": [], "retired": []}
        with patch.object(cut, "ARCHIVE", hashlib.sha256(raw).hexdigest()):
            cut.check_public(raw, catalog, empty)
            for key in empty:
                with self.assertRaises(RuntimeError):
                    cut.check_public(raw, catalog, {**empty, key: ["changed"]})
            for edit in ({"id": "other"}, {"version": "1"}, {"sha256": "ab"}, {"approval": {}}):
                with self.assertRaises(RuntimeError):
                    cut.check_public(raw, {"plugins": [{**listing, **edit}]}, empty)
            with self.assertRaisesRegex(RuntimeError, "snapshot"):
                cut.check_public(raw + b" ", catalog, empty)


if __name__ == "__main__":
    unittest.main()

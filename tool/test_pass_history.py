import unittest
from unittest.mock import patch

import pass_history as p


def deployment_events():
    rows = []
    for name in ['circlePassV1', 'circlePass']:
        old = p.OLD[name]
        event = dict(address=old['address'], blockNumber=hex(old['block']), transactionHash=old['tx'])
        owner = old['owner'][2:].lower().zfill(64)
        rows.append(dict(**event, logIndex='0x0', topics=[p.OWNED, '0x' + '0'*64, '0x' + owner], data='0x'))
        rows.append(dict(**event, logIndex='0x1', topics=[p.FEE], data='0x' + format(500, '064x') + owner))
    return rows


class Migration(unittest.TestCase):
    def test_windows_cover_every_block_exactly_once(self):
        expected = p.FIRST
        for low in range(p.FIRST, p.CUT + 1, 10000):
            batch = p.batch(low, p.CUT)
            self.assertLessEqual(len(batch), 100)
            for query in batch:
                window = query['params'][0]
                self.assertEqual(window['address'], p.SOURCE)
                self.assertEqual(int(window['fromBlock'], 16), expected)
                expected = int(window['toBlock'], 16) + 1
                self.assertLessEqual(expected - query['id'], 100)
        self.assertEqual(expected, p.CUT + 1)

    def test_bad_batches_stop_the_scan(self):
        queries = p.batch(p.FIRST, p.FIRST + 100)
        a, b = [dict(id=q['id'], result=[]) for q in queries]
        self.assertEqual(p.parse(queries, [b, a]), [])
        for rows in ([a], [a, a], [a, dict(b, error='timeout')], [a, dict(b, result=deployment_events())]):
            with self.assertRaises(ValueError):
                p.parse(queries, rows)

    def test_constructor_is_the_only_allowed_activity(self):
        events = deployment_events()
        p.check_events(events[::-1])
        for rows in (events[1:], events + [dict(events[0], topics=['Bought'])],
                     [dict(events[0], topics=['TermsSet']), *events[1:]],
                     [dict(events[0], removed=True), *events[1:]],
                     [dict(events[0], transactionHash='0x01'), *events[1:]]):
            with self.assertRaises(ValueError):
                p.check_events(rows)

    def test_escrow_or_wrong_token_blocks_migration(self):
        snap = p.STARDUST['snapshot']
        args = [hex(10143), dict(hash=snap['blockHash'])]
        state = [int(p.OLD['token']['address'], 16), 0, int(snap['contract'], 16), 0]
        for i in range(len(state)):
            wrong = list(state)
            wrong[i] += 1
            with patch.object(p, 'rpc', side_effect=args), patch.object(p, 'call', side_effect=wrong):
                with self.assertRaises(ValueError):
                    p.verify_source('fixture')

    def test_even_one_post_freeze_event_blocks_cutover(self):
        with patch.object(p, 'rpc', return_value=dict(number=hex(p.CUT+1))), patch.object(p, 'collect', return_value=[{}]):
            with self.assertRaisesRegex(ValueError, 'Post-freeze activity'):
                p.since_cutoff()

    def test_readback_rejects_changed_fee_or_domain(self):
        state = [int(p.STARDUST['token']['address'], 16), int(p.STARDUST['owner'], 16),
                 int(p.STARDUST['deployer'], 16), 500, 0, 0, 0, 604800, 1000, 3650, 2**64-1, int(p.DOMAIN, 16)]
        with patch.object(p, 'rpc', return_value=hex(143)):
            with patch.object(p, 'call', side_effect=state):
                p.readback('fixture', 100)
            for i in range(len(state)):
                wrong = list(state)
                wrong[i] += 1
                with patch.object(p, 'call', side_effect=wrong), self.assertRaises(ValueError):
                    p.readback('fixture', 100)

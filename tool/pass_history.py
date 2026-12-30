"""Read-only migration checks for CirclePass. Stop on any unexpected entitlement, withdrawal or credit."""
import argparse
from contextlib import closing
import http.client
import json
from pathlib import Path
import time

DEPLOYMENTS = Path(__file__).resolve().parents[1] / 'deployments'
OLD = json.loads((DEPLOYMENTS / 'monad-testnet.json').read_text())
STARDUST = json.loads((DEPLOYMENTS / 'stardust-mainnet.json').read_text())
SOURCE = ['0xa42dd249d9744c80c6354b27045bbae2b0662cb5', '0x0756914af1a02f5bfac391eaedece4d1c57eff05']
PRIMARY, SECONDARY = 'testnet-rpc.monad.xyz', 'rpc.ankr.com/monad_testnet'
FIRST, CUT = 86751123, 92496743
# OwnershipTransferred(address,address), FeeChanged(uint16,address)
OWNED = '0x8be0079c531659141344cd1fd0a4f28419497f9722a3daafe3b4186f6b6457e0'
FEE = '0xb55a7a0e5530c9639261e74243ac6668c80b2a90b1efbd46a12e069b3223a8ba'
TARGET = '0x3E0F20D250c43A0A513795D0E64e6d2a53060fBA'
DOMAIN = '0xea561f4f29921dbdec497d0ddd789bd8d251b8ca10ecba05622120896a2ee9c1'
HEADERS = {'Content-Type': 'application/json', 'User-Agent': 'Uplink-CirclePass/1'}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def batch(low, end):
    # Inclusive windows, at most 100 blocks and 100 requests per batch.
    return [
        dict(id=i, jsonrpc='2.0', method='eth_getLogs', params=[
            dict(address=SOURCE, fromBlock=hex(i), toBlock=hex(min(i + 99, end)))
        ])
        for i in range(low, min(low + 10000, end + 1), 100)
    ]


def parse(queries, replies):
    periods = {q['id']: int(q['params'][0]['toBlock'], 16) for q in queries}
    check(isinstance(replies, list), 'Bad batch')
    rows = []
    for answer in replies:
        i = answer['id']
        check(i in periods and not answer.get('error') and isinstance(answer.get('result'), list),
              'Incomplete log batch')
        last = periods.pop(i)
        for log in answer['result']:
            check(log['address'].lower() in SOURCE and i <= int(log['blockNumber'], 16) <= last
                  and not log.get('removed') and log['topics'], 'Unexpected log')
            rows.append(log)
    check(not periods, 'Missing blocks in batch')
    return rows


def request(conn, path, body):
    conn.request('POST', path, json.dumps(body), HEADERS)
    response = conn.getresponse()
    payload = response.read(2**21)
    check(response.status == 200 and len(payload) < 2**21, 'Incomplete RPC response')
    return json.loads(payload)


def collect(first, end):
    check(first <= end, 'Invalid block interval')
    rows = []
    with closing(http.client.HTTPSConnection(PRIMARY, timeout=30)) as conn:
        for low in range(first, end + 1, 10000):
            queries = batch(low, end)
            for attempt in range(6):
                start = time.monotonic()
                try:
                    rows.extend(parse(queries, request(conn, '/', queries)))
                    break
                except (OSError, http.client.HTTPException, ValueError):
                    conn.close()
                    if attempt == 5:
                        raise
                    time.sleep(2**attempt)
            if (low - first) % 200000 == 0 or low + 10000 > end:
                print('Through', min(end, low + 9999), len(rows), 'events', flush=True)
            time.sleep(max(0, 0.45 - (time.monotonic() - start)))
    return rows


def check_events(rows):
    # Every mutation emitted an event. Even an owner setting terms without a sale
    # must stop an empty launch. The only allowed events are the constructor's.
    check(len(rows) == 4, 'CirclePass history changed or incomplete. Stop migration.')
    for index, name in enumerate(['circlePassV1', 'circlePass']):
        old = OLD[name]
        address = old['address'].lower()
        check(address == SOURCE[index], 'Wrong archive')
        found = sorted((r for r in rows if r['address'].lower() == address), key=lambda r: int(r['logIndex'], 16))
        check(len(found) == 2 and all(r['transactionHash'].lower() == old['tx'].lower()
              and int(r['blockNumber'], 16) == old['block'] and not r.get('removed') for r in found),
              'Unexpected deployment events')
        owner, fee = found
        check(owner['topics'] == [OWNED, '0x' + '0'*64, '0x' + old['owner'][2:].lower().zfill(64)]
              and owner['data'] == '0x', 'Unexpected ownership change')
        check(fee['topics'] == [FEE] and fee['data'] == '0x' + format(500, '064x') + old['treasury'][2:].lower().zfill(64),
              'Unexpected fee change')


def rpc(url, method, params):
    host, _, path = url.partition('/')
    with closing(http.client.HTTPSConnection(host, timeout=25)) as conn:
        body = request(conn, '/' + path, dict(id=1, jsonrpc='2.0', method=method, params=params))
    check(body['id'] == 1 and not body.get('error') and body.get('result') is not None, 'RPC failed')
    return body['result']


def call(url, addr, selector, block):
    data = rpc(url, 'eth_call', [dict(to=addr, data='0x' + selector), hex(block)])
    check(len(data) == 66 and data.startswith('0x'), 'Bad ABI result')
    return int(data, 16)


def verify_source(url):
    frozen = STARDUST['snapshot']
    check(int(rpc(url, 'eth_chainId', []), 16) == frozen['chain'] == 10143 and frozen['block'] == CUT, 'Wrong snapshot')
    check(rpc(url, 'eth_getBlockByNumber', [hex(CUT), False])['hash'] == frozen['blockHash'], 'Changed snapshot')
    check(OLD['circlePassV1']['block'] == FIRST and OLD['circlePass']['block'] > FIRST, 'Wrong first block')
    for addr, token in zip(SOURCE, [OLD['token']['address'], frozen['contract']]):
        check(call(url, addr, 'fc0c546a', CUT) == int(token, 16), 'Unexpected token')
        check(call(url, token, '70a08231' + addr[2:].zfill(64), CUT) == 0, 'Outstanding escrow')


def since_cutoff():
    final = rpc(PRIMARY, 'eth_getBlockByNumber', ['finalized', False])
    height = int(final['number'], 16)
    check(not collect(CUT + 1, height), 'Post-freeze activity. Reconcile before proceeding.')
    check(rpc(SECONDARY, 'eth_getBlockByNumber', [hex(height), False])['hash'] == final['hash'], 'Block mismatch')
    print('No later events through', height, final['hash'])


def readback(url, block):
    check(int(rpc(url, 'eth_chainId', []), 16) == 143, 'Wrong network')
    for name, selector, expected in [
        ('token', 'fc0c546a', int(STARDUST['token']['address'], 16)),
        ('owner', '8da5cb5b', int(STARDUST['owner'], 16)),
        ('treasury', '61d027b3', int(STARDUST['deployer'], 16)),
        ('feeBps', '24a9d853', 500), ('pendingOwner', 'e30c3978', 0),
        ('pendingFeeAt', '9a328a9d', 0), ('pendingFeeBps', '4c618e68', 0),
        ('NOTICE', '4bfee686', 604800), ('MAX_FEE_BPS', 'd55be8c6', 1000),
        ('MAX_PERIODS', '0a254640', 3650), ('FOREVER', '8d721751', 2**64-1),
        ('domainSeparator', 'f698da25', int(DOMAIN, 16)),
    ]:
        check(call(url, TARGET, selector, block) == expected, 'Incorrect ' + name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--readback', type=int, metavar='BLOCK', help='verify deployment at a mainnet block')
    group.add_argument('--since-cutoff', action='store_true', help='repeat the post-freeze check only')
    options = parser.parse_args()
    if options.readback is not None:
        readback('rpc.monad.xyz', options.readback)
        print('CirclePass mainnet readback OK', TARGET)
    else:
        verify_source(PRIMARY)
        if not options.since_cutoff:
            check_events(collect(FIRST, CUT))
            print('Empty at snapshot', CUT, 'for both contracts. No grants, payments or escrow to import.')
        verify_source(SECONDARY)
        since_cutoff()

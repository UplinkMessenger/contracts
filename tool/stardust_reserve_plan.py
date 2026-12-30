#!/usr/bin/env python3
"""Read-only Safe preflight for the recurring Stardust reserve. Never signs or broadcasts."""
import argparse
import json
import time

from mainnet_collectibles import require, word
import mainnet_safe as safe
import stardust_pilot as p

DAILY = 650_000 * p.UNIT


def terms(state):
    require(state['safe'] == p.SAFE and state['pilotStatus'] == state['activated'] == 1,
            'Unexpected Safe or missing finalized pilot')
    require(state['dailyMintCap'] == p.REWARDS and
            state['pendingLimitsAt'] == state['pendingMaxPerClaim'] == state['pendingDailyMintCap'] == 0,
            'Existing limits or pending proposal changed. Do not overwrite.')
    require(state['totalSupply'] + DAILY <= 1_000_000_000 * p.UNIT, 'Insufficient supply headroom')
    return payload(state['nonce'])


def payload(nonce):
    require(type(nonce) is int and 0 <= nonce < 2**64, 'Bad nonce')
    data = 'c4590d3f' + word(p.AMOUNT) + word(DAILY)
    prefix = word(p.BRIDGE) + word(0)
    fields = prefix + safe.keccak('0x' + data)[2:] + word(0) * 6 + word(nonce)
    digest = safe.keccak('0x1901' + safe.domain(p.SAFE)[2:] + safe.keccak('0x' + safe.TX_TYPE + fields)[2:])
    getter = 'd8d11f78' + prefix + word(320) + word(0) * 6 + word(nonce) + safe.blob(data)
    return '0x' + data, digest, getter


class ReserveCall(safe.Call):
    def __init__(self, nonce):
        data, self.digest, _ = payload(nonce)
        self.action, self.nonce, self.target, self.data = 'reserve', nonce, p.BRIDGE, data[2:]
        self.head = word(self.target) + word(0) + word(320) + word(0) * 6
        self.tail = safe.blob(self.data)


def review():
    state = p.inspect(p.SALE, p.SALE_RUNTIME)
    data, digest, getter = terms(state)

    def check(rpc):
        head = p.Snapshot(rpc, state)
        require(head.read(p.SAFE, getter) == digest, 'Safe digest mismatch')
        require(rpc('eth_call', {'from': p.SAFE, 'to': p.BRIDGE, 'data': data}, head.at) == '0x',
                'Simulation failed')
        return True

    p.both([p.Rpc(url) for url in p.RPCS], check)
    require(-5 <= time.time() - state['timestamp'] <= 90, 'Rerun with a fresh snapshot')
    return dict(block=state['block'], blockHash=state['blockHash'], timestamp=state['timestamp'],
                safe=p.SAFE, nonce=state['nonce'], chainId=143, to=p.BRIDGE, value='0', operation=0,
                data=data, digest=digest, maxPerClaimSdust=50_000, dailyCapSdust=650_000,
                delaySeconds=p.DELAY, status='Unsigned. The delay has not started.')


def builder(plan):
    data, digest, _ = payload(plan['nonce'])
    require((plan['safe'], plan['chainId'], plan['to'], plan['value'], plan['operation'], plan['data'], plan['digest'])
            == (p.SAFE, 143, p.BRIDGE, '0', 0, data, digest), 'Changed transaction')
    meta = dict(name=None, createdFromSafeAddress=p.SAFE, description=(
        f"Single direct CALL. Nonce {plan['nonce']}. Safe hash {digest}. Check live limits and nonce before signing."))
    obj = dict(version='1.0', chainId='143', createdAt=plan['timestamp'] * 1000, meta=meta,
               transactions=[dict(to=p.BRIDGE, value='0', data=data)])
    meta['checksum'] = safe.keccak('0x' + p._serialize(obj).encode().hex())
    meta['name'] = 'Uplink - propose 650,000 SDUST per day, 50,000 per claim'
    return obj


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--builder', action='store_true')
    args = parser.parse_args()
    result = review()
    print(json.dumps(builder(result) if args.builder else result, indent=2))

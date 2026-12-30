"""Preflight the two direct governance actions for the replacement bridge."""
import time
import mainnet_safe as safe
import mainnet_stardust_bridge65 as new
import stardust_pilot as p
from mainnet_collectibles import require, word

# Explicitly separate from the historical pilot and the retired 550k increase.
# Neither operation can sign, accept the switch, pay a recipient or issue tokens.
class SwitchCall(safe.Call):
    def __init__(self, action, nonce):
        require(action in ('switch', 'clear') and nonce == (11 if action == 'switch' else 12),
                'Re-review any intervening Safe transaction')
        self.nonce, self.action = nonce, action
        if action == 'switch':
            self.target = p.TOKEN
            self.data = p.selector('setMinter(address)') + word(new.TARGET)
        else:
            self.target, data = p.encode('restore')
            self.data = data[2:]
        args = word(self.target) + word(0)
        fields = args + safe.keccak('0x' + self.data)[2:] + word(0) * 6 + word(nonce)
        self.digest = safe.keccak('0x1901' + safe.domain(p.SAFE)[2:] + safe.keccak('0x' + safe.TX_TYPE + fields)[2:])
        self.head = args + word(320) + word(0) * 6
        self.tail = safe.blob(self.data)


def current(action):
    rpcs = [p.Rpc(url) for url in p.RPCS]
    head = p._head(rpcs)
    def check(rpc):
        r = p.Snapshot(rpc, head)
        require(safe.keccak(rpc('eth_getCode', new.TARGET, r.at)) == new.RUNTIME,
                'Incorrect replacement runtime')
        require(safe.keccak(rpc('eth_getCode', p.TOKEN, r.at)) == new.prior.SDUST_RUNTIME_KECCAK,
                'Incorrect token runtime')
        require(p.data_hash(rpc('eth_getCode', p.BRIDGE, r.at)) ==
                p.MANIFEST['transactions']['StardustBridgeV2']['runtimeSha256'], 'Unexpected outgoing bridge')
        nonce = safe.Safe.verify_safe(r)
        common = dict(owner=p.SAFE, guardian=new.GUARDIAN, pendingOwner=0, paused=0, ROLE_DELAY=p.DELAY, ROLE_WINDOW=p.WINDOW)
        roles = dict(**common, token=p.TOKEN, signer=new.SIGNER, pendingSigner=0, pendingSignerAt=0)
        checks = {
            p.TOKEN:dict(**common, minter=p.BRIDGE, cap=10**9 * p.UNIT, spender=p.PAYER, pendingSpender=0),
            p.BRIDGE:dict(**roles, maxPerClaim=p.AMOUNT, dailyMintCap=p.REWARDS,
                          pendingMaxPerClaim=p.AMOUNT, pendingDailyMintCap=650_000*p.UNIT, pendingLimitsAt=1799259700),
            new.TARGET:dict(**roles, maxPerClaim=new.MAX_CLAIM, dailyMintCap=new.LIMIT, hardDailyCap=new.LIMIT,
                            pendingLimitsAt=0, pendingMaxPerClaim=0, pendingDailyMintCap=0)
        }
        for target, fields in checks.items():
            for name, value in fields.items():
                require(r.read(target, p.selector(name+'()')) == '0x'+word(value), 'Changed '+target+'.'+name)
        pending = r.read(p.TOKEN,p.selector('pendingMinter()'))
        eta = p.decimal(r.read(p.TOKEN,p.selector('pendingMinterAt()')))
        if action == 'switch':
            require(pending == '0x'+word(0) and eta == 0, 'A minter is already pending')
        elif action == 'clear':
            require(pending == '0x'+word(new.TARGET) and head['timestamp'] < eta <= head['timestamp'] + p.DELAY,
                    'Missing pending minter')
        else:
            raise RuntimeError('Unsupported action')
        tx = SwitchCall(action,nonce)
        require(r.read(p.SAFE,tx.getter()) == tx.digest, 'Safe digest mismatch')
        result=rpc('eth_call', {'from':p.SAFE,'to':tx.target,'data':'0x'+tx.data}, r.at)
        require(result == '0x', 'Simulation failed')
        return dict(action=action, safe=p.SAFE, value=0, nonce=nonce, target=tx.target,
                    data='0x'+tx.data, digest=tx.digest)
    result = p.both(rpcs,check)
    require(-5 <= time.time()-head['timestamp'] <= 90,'Stale snapshot')
    return result

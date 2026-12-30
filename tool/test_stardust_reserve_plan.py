import unittest
from mainnet_collectibles import word
import mainnet_pilot_safe as signing
import stardust_reserve_plan as r

class ReservePlan(unittest.TestCase):
    def setUp(self):
        self.state = dict(safe=r.p.SAFE, nonce=10, activated=1, pilotStatus=1, totalSupply=148524 * 10**18,
                          dailyMintCap=500000 * 10**18, pendingLimitsAt=0, pendingMaxPerClaim=0, pendingDailyMintCap=0)

    def test_direct_call_matches_monad_safe(self):
        data, digest, getter = r.terms(self.state)
        self.assertEqual(data, '0xc4590d3f' + word(50000 * 10**18) + word(650000 * 10**18))
        self.assertEqual(digest, '0xed360afcf6d406f3b26877d03c6d88eccee08a084eda60bd665b559ed80b1b9b')
        plan = dict(safe=r.p.SAFE, value=0, nonce=10, action='reserve', target=r.p.BRIDGE, data=data, digest=digest)
        self.assertEqual(signing.checked_call(plan).getter(), getter)
        for k,v in [('nonce',11), ('data',data[:-1]+'1'), ('value',1), ('target',r.p.SALE), ('digest','0x00')]:
            with self.assertRaises(RuntimeError):
                signing.checked_call({**plan,k:v})

    def test_never_replace_other_governance(self):
        for k,v in [('safe',r.p.SALE),('nonce',-1),('dailyMintCap',r.DAILY),('pendingLimitsAt',100),
                    ('pendingDailyMintCap',r.DAILY),('pendingMaxPerClaim',1),('activated',0),('totalSupply',10**27)]:
            with self.assertRaises(RuntimeError):
                r.terms({**self.state,k:v})

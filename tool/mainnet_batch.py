#!/usr/bin/env python3
"""Verify or deploy the single immutable username checkout on Monad 143. Never appoint a registrar."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

import mainnet_collectibles as base
from mainnet_collectibles import require, word, data_hash, decimal
from mainnet_safe import Safe, keccak
from stardust_launch import RoleCall
from check_username_migration import DIRECTORY, COLLECTION, TREASURY, ISSUER

NAME = 'UplinkBatchRegistrar'
PIN = 'be2e3457e25bb36d22d589e64072826b3eb007fd2905277538effe651916ef7e'
ENDPOINTS = ('https://rpc2.monad.xyz', 'https://rpc3.monad.xyz')
NONCE = 12
TARGET = '0x3706ba2996fb2e59e2c2c86136d9a6d2d3a525e1'
CODE_HASH = '0x4ca104fa289d69a7f6d0000f8a049f644daf2a6bb6093e57c01cb69eee915d79'
MAX_GAS = 1_860_802  # Rehearsed constructor estimate plus 15%
MAX_PRICE = 120 * base.GWEI
MAX_FEE = MAX_GAS * MAX_PRICE
LIMITS = {'collection': COLLECTION, 'PRICE': 10**18, 'MAX_ITEMS': 50, 'ITEM_GAS': 450000,
          'ROW_OVERHEAD': 15000, 'BATCH_OVERHEAD': 100000, 'REFUND_GAS': 50000}


def build():
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(['forge', 'build', '--offline', '--no-cache', '--quiet', '--out', out,
                        'src/' + NAME + '.sol'], cwd=base.ROOT, env=base.ENV, check=True)
        obj = json.loads((Path(out) / (NAME + '.sol') / (NAME + '.json')).read_text())
        require(data_hash(obj['bytecode']['object']) == PIN, 'Unexpected helper build')
        return obj


def verify_immutables(obj, code, target):
    base.check_runtime(obj, code)
    def hash_text(s):
        return keccak('0x' + s.encode().hex())[2:]
    fields = ['Uplink Batch Registrar', '1']
    tag = hash_text('EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)')
    separator = keccak('0x'+tag+''.join(map(hash_text,fields))+word(143)+word(target))[2:]
    expected = [word(target),word(143),separator,*map(hash_text,fields),*([word(COLLECTION)]*12)]
    expected += [s.encode().hex().ljust(62,'0')+f'{len(s):02x}' for s in fields]
    raw = bytes.fromhex(code[2:])
    actual = [raw[ref['start']:ref['start']+32].hex()
              for refs in obj['deployedBytecode']['immutableReferences'].values() for ref in refs]
    require(Counter(actual)==Counter(expected),'Unexpected helper immutable values')


def together(nodes, read):
    with ThreadPoolExecutor(len(nodes)) as pool:
        answers = list(pool.map(read, nodes))
    require(len(answers) == 2 and answers[0] == answers[1], 'The two providers disagree')
    return answers[0]


class Companion(Safe):
    """Reuse the original read-only Safe verification and offline encrypted wallet signer."""
    def __init__(self, launch, journal, key, builds, rpc):
        original = json.loads(launch.read_text())
        args = argparse.Namespace(state=launch, members=original['members'], deployer=TREASURY, keystore=key)
        super().__init__(args, builds, rpc)
        require(self.market == COLLECTION and self.directory == DIRECTORY and self.roles['issuer'] == ISSUER
                and len(self.actions) == 2, 'Require the activated original directory and collection')
        self.journal = journal

    def init(self, name):
        if name == NAME:
            return self.builds[NAME]['bytecode']['object'] + word(COLLECTION)
        return super().init(name)

    def call(self, action, nonce):
        if action not in ('minter','spender'):
            return super().call(action, nonce)
        record=json.loads((base.ROOT/'deployments/stardust-mainnet.json').read_text())
        role=RoleCall(action, record['token']['address'], record['bridge']['address'],nonce)
        require(self.read(self.safe, role.getter())==role.digest, 'Stardust Safe digest mismatch')
        return role

    def preflight(self):
        # The same Safe made exactly two more calls after activating usernames.
        # Verify both call payloads and canonical receipts, never relax the nonce check.
        nonce = self.verify_safe()
        record=json.loads((base.ROOT/'deployments/stardust-mainnet.json').read_text())
        later=json.loads((self.args.state.parent.parent/'stardust-mainnet-143/launch.json').read_text())['steps'][2:]
        require([s['action'] for s in later]==['minter','spender'] and
                all(s['tx']==record['transactions'][s['action']]['hash'] for s in later),
                'Wrong Stardust Safe history')
        actions=self.actions+later
        require([s['safeNonce'] for s in actions]==list(range(nonce)), 'Unexplained Safe actions')
        times=[self.verify_action(s) for s in actions]
        for original in self.steps:
            self.verify(original,registrar=COLLECTION,started=times[1])
        self.validate_registry()
        return (self.directory, self.market, self.roles, self.state['members'])

    def quote(self):
        nonce = self.nonce()
        target = self.predict(nonce)
        require(nonce == NONCE and target == TARGET, "Unexpected sender nonce or companion address. Do not resend.")
        require(self.rpc('eth_getCode', target, 'latest') == '0x', 'Predicted address occupied')
        tx = {'from': TREASURY, 'nonce': hex(nonce), 'value': '0x0', 'data': self.init(NAME)}
        gas = decimal(self.rpc('eth_estimateGas', tx))
        limit = (gas * 115 + 99) // 100
        require(0 < gas <= limit <= MAX_GAS, 'Unexpected deployment estimate')
        tip = decimal(self.rpc('eth_maxPriorityFeePerGas'))
        price = decimal(self.rpc('eth_getBlockByNumber','latest',False)['baseFeePerGas'])
        require(0 < price and 0 <= tip <= 2 * base.GWEI and tip + price <= MAX_PRICE,
                'Fees outside reviewed limits')
        require(decimal(self.rpc('eth_getBalance', TREASURY, self.at)) >= limit * MAX_PRICE,
                'Insufficient finalized deployment balance')
        code = self.rpc('eth_call', {**tx, 'gas': hex(limit)}, self.at)
        verify_immutables(self.builds[NAME], code, target)
        require(keccak(code) == CODE_HASH, "Unexpected constructor result")
        return dict(contract=NAME, chain=143, address=target, collection=COLLECTION, nonce=nonce, gas=limit,
                    maxFeePerGas=MAX_PRICE, maxPriorityFeePerGas=tip, runtimeSha256=data_hash(code),
                    codeHash=keccak(code))

    def check_step(self, step):
        require(step['nonce']==NONCE and step['address']==TARGET and step['codeHash']==CODE_HASH
                and step['contract'] == NAME and step['chain'] == 143 and step['collection'] == COLLECTION
                and step['address'] == self.predict(step['nonce']) and 0 < step['gas'] <= MAX_GAS
                and 0 < step['maxFeePerGas'] <= MAX_PRICE and 0 <= step['maxPriorityFeePerGas'] <= 2 * base.GWEI
                and re.fullmatch('0x[0-9a-f]{64}', step['tx']), 'Unexpected deployment record')

    def finalized(self, step):
        self.check_step(step)
        self.network()
        receipt = self.rpc('eth_getTransactionReceipt',step['tx'])
        if not receipt or decimal(receipt['blockNumber']) > self.height:
            return None
        require(decimal(receipt['status']) == 1 and receipt['transactionHash'].lower() == step['tx']
                and receipt['from'].lower() == TREASURY and receipt['contractAddress'].lower() == step['address']
                and self.rpc('eth_getBlockByNumber',receipt['blockNumber'],False)['hash'] == receipt['blockHash'],
                'Deployment did not finalize successfully')
        tx = self.rpc('eth_getTransactionByHash',step['tx'])
        self.check_tx(step,tx)
        require(tx['hash'].lower() == step['tx'] and tx['blockHash'] == receipt['blockHash'], 'Transaction mismatch')
        code = self.rpc('eth_getCode',step['address'],self.at)
        verify_immutables(self.builds[NAME], code, step['address'])
        require(data_hash(code) == step['runtimeSha256'] and keccak(code) == step['codeHash'],
                'Runtime differs from constructor simulation')
        for method, value in LIMITS.items():
            selector = self.builds[NAME]['methodIdentifiers'][method + '()']
            require(self.read(step['address'],selector) == '0x' + word(value), 'Incorrect '+method)
        self.validate_registry()
        gas = decimal(receipt['gasUsed'])
        price = decimal(receipt['effectiveGasPrice'])
        require(0 < price <= step['maxFeePerGas'], 'Inconsistent gas price')
        fee = gas * price
        require(0 < gas <= step['gas'] and 0 < fee <= MAX_FEE, 'Inconsistent receipt amounts')
        return {**step, 'block':decimal(receipt['blockNumber']), 'blockHash':receipt['blockHash'],
                'gasUsed':gas,'paidWei':str(fee)}

    def validate_registry(self):
        for name, target, fields in [
            (base.DIRECTORY,DIRECTORY,{'registrar':COLLECTION,'pendingRegistrar':0,'paused':0}),
            (base.MARKET,COLLECTION,{'signer':ISSUER,'active':1,'treasury':TREASURY,'MINT_PRICE':10**18,
                                     'pendingSigner':0,'SALE_FEE_BPS':300}),
        ]:
            for method,value in fields.items():
                selector=self.builds[name]['methodIdentifiers'][method+'()']
                require(self.read(target,selector)=='0x'+word(value),'Registry changed during review')


def run(nodes, path, send):
    require(not path.is_symlink(), 'Unexpected journal link')
    if path.exists():
        require(not send,'Already submitted or recorded. Verify without --broadcast. Never resend.')
        result = together(nodes,lambda n:n.finalized(json.loads(path.read_text())))
        require(result,'Not finalized. Verify this same journal again without sending.')
        base.save(path,result)
        print('Verified',json.dumps(result))
        return
    together(nodes,lambda n:n.preflight())
    step = together(nodes,lambda n:n.quote())
    print('Monad 143. Create only. Zero value. Deployer', TREASURY)
    print(json.dumps(step,indent=2))
    print('Maximum transaction cost',step['gas']*step['maxFeePerGas']/1e18,'MON',flush=True)
    if not send:
        print('Read only. No transaction sent.')
        return
    txid, raw = nodes[0].sign(step)
    def fresh(node):
        node.network()
        node.validate_registry()
        return node.quote()
    require(together(nodes,fresh)==step,'Deployment terms changed. No transaction sent.')
    require(not path.exists(), 'Concurrent deployment. Stop.')
    step['tx'] = txid.lower()
    base.save(path,step)
    print('Transaction',step['tx'],flush=True)
    require(nodes[0].rpc('eth_sendRawTransaction',raw).lower()==step['tx'],'RPC hash mismatch. Do not resend.')
    for _ in range(45):
        time.sleep(2)
        if all(n.rpc('eth_getTransactionReceipt',step['tx']) for n in nodes):
            result=together(nodes,lambda n:n.finalized(step))
            if result:
                base.save(path,result)
                print('Verified',json.dumps(result))
                return
    raise RuntimeError('Check finality using the same journal, without --broadcast.')


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument('--launch',required=True,type=Path,help='Existing public username-launch.json')
    p.add_argument('--keystore',type=Path,help='Original encrypted deployer file, for --broadcast only')
    p.add_argument('--broadcast',action='store_true')
    args=p.parse_args()
    require(args.broadcast==bool(args.keystore),'Only broadcast requires the encrypted deployer.')
    path=args.launch.with_name('username-batch-143.json')
    require(path!=args.launch and (not args.keystore or args.keystore.resolve()!=path.resolve()),'Invalid journal path')
    with open(str(args.launch)+'.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        builds={**base.artifacts(),NAME:build()}
        nodes=[Companion(args.launch,path,args.keystore,builds,base.Rpc(url)) for url in ENDPOINTS]
        run(nodes,path,args.broadcast)


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit(f'Stopped ({type(exc).__name__}). Check the public journal before taking any further action.')

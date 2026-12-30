# Monad gas rehearsal for batch usernames

The [subsequent mainnet deployment](../deployments/username-batch-mainnet.json) finalized at block 135349754.
It used 1,860,802 gas at 102 Gwei for **0.189801804 MON**. No usernames were minted in that transaction.

The figures below come from a separate read-only rehearsal of the
[batch helper](BATCH_REGISTRATION.md). Deployment and activation remain separate decisions in
the [migration plan](USERNAME_MIGRATION.md).

## Recorded result

On 2026-12-30 at 16:00:30 UTC, Monad mainnet (143) finalized block 135346400 had hash
`0xdf6520d4b0de94e23c0e6f0e1475e49d563f22aa89c6dd46daf2c8e2b1493ceb`.
The two [public RPC endpoints](https://docs.monad.xyz/developer-essentials/network-information)
`rpc.monad.xyz` and `rpc2.monad.xyz` agreed on that block, the existing code, the simulated
constructor runtime and each gas estimate below. Both quoted 102 Gwei. They may share infrastructure.

**Constructor.** The estimate was **1,618,088 gas** for the exact creation bytecode plus the
existing collection address, with zero value. At 102 Gwei that limit would cost 0.165044976 MON.
With 15% headroom (1,860,802 gas) and a 120 Gwei ceiling, the deployment budget would be
**0.22329624 MON**. The throwaway CREATE address affects the EIP-712 cache. Verify the exact
runtime again using the actual deployment address and nonce before any launch.

**Checkouts.** Each recipient was a different simulated externally owned account. Each call
returned the full requested count at both the quoted and padded limits. Each wallet ceiling below
uses the greater of the two estimates plus 10%, rounded up, and 112.2 Gwei (102 plus 10%).

| Rows delivered | RPC gas estimate | Padded gas limit | Gas at 102 Gwei (MON) | Gas ceiling (MON) | Mint value (MON) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 of 1 | 665,472 | 732,020 | 0.07466604 | 0.082132644 | 1 |
| 2 of 2 | 1,132,035 | 1,245,239 | 0.127014378 | 0.1397158158 | 2 |
| 3 of 3 | 1,607,060 | 1,767,766 | 0.180312132 | 0.1983433452 | 3 |
| 50 of 50 | 23,745,803 | 26,120,384 | 2.664279168 | 2.9307070848 | 50 |

The 50-row stress test fit the network's 30,000,000 gas ceiling. Keep the lower client and
issuer caps. A duplicate in the middle of a three-row call returned **2** on both endpoints.
The contract refunds skipped mint fees. Gas remains payable on the submitted limit, including
headroom, under [Monad gas pricing](https://docs.monad.xyz/developer-essentials/gas-pricing).
For example, three successful registrations in this quote require up to 3.1983433452 MON.

## Reproduce

Use the repository's pinned dependencies and installed Foundry tools. The first command is
offline. The second needs HTTPS and a short-lived loopback-only Anvil process.

```sh
python3 -B tool/test_simulate_batch_gas.py -v
python3 -B tool/simulate_batch_gas.py
```

The [probe](../tool/simulate_batch_gas.py) accepts no wallet, addresses, RPC override, payload,
credentials or broadcast option. It rebuilds from source offline, checks the creation pins and
the production collection and directory bytecode, and estimates the constructor without any
state override. It calls that constructor in simulation and checks the runtime, including
the collection address and cached EIP-712 domain values. The pinned artifacts for this run were compiled with solc 0.8.24 from revision `35738f6`.

| SHA-256 of raw bytes | Digest |
| --- | --- |
| Helper creation code before constructor argument | `be2e3457e25bb36d22d589e64072826b3eb007fd2905277538effe651916ef7e` |
| Live collection runtime | `e24bc245cb56c2a779e6b0b3c7505a9ed48cd0de783337994bac327b2ba1fa6e` |
| Live directory runtime | `d804d5556b03b658ebdd53b4df16da5a1ac19bcf9a371575246dc9a1090d5512` |

For each rehearsal Anvil creates random disposable accounts and signs synthetic EIP-712
`HolderMint` and `Delivery` messages locally. Only synthetic call data and public state reach
the RPCs. The probe supplies temporary state overrides to `eth_call` and `eth_estimateGas`
for the mock helper code and initial reentrancy guard, a mock issuer in collection slot 9, and
100 MON of simulated payer balance. It checks the issuer and collection getters before use.
The live issuer never signs. No usernames, customer wallets or reservations are supplied.

Replays use a fresh common finalized block. Signature bytes, estimates and prices can vary.
These numbers model the current holder path on Monad's [opcode schedule](https://docs.monad.xyz/developer-essentials/opcode-pricing).
Smart-wallet callbacks, congestion, different eligibility and checkout races can change results.
A successful RPC call can still mean zero deliveries. Verify the returned count before signing,
then reconcile finalized transfers, settlement and refunds independently after a real checkout.

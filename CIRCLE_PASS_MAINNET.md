# Paid circles on Monad

## Before publishing the mainnet pin

Run `python3 -B tool/pass_history.py` from the contracts repository. This reads public data only. It checks both
previous CirclePass contracts from the first deployment at 86,751,123 through the Stardust snapshot at 92,496,743.
Every block is queried and only the known ownership and fee events at deployment are accepted. Two RPC providers
must agree on the snapshot hash. Each contract must hold zero of its own Stardust token.

The initial scan found exactly those four events. No terms, time-limited or lifetime grants, spent balances, deposits,
withdrawals or outstanding credits need importing. Ownership of the new contract goes to the existing Uplink Safe.
The app retains owner-signed history and free member access. A circle owner publishing fresh prices must sign again.
Members approve the exact amount anew. The new chain and contract do not inherit spending approvals or old signatures.

Repeat `python3 -B tool/pass_history.py --since-cutoff` immediately before enabling payments. This checks all later
finalized blocks for activity. **Stop on an incomplete check or any unexpected event.** Reconcile the affected rights,
payees and account balances before proceeding. Do not simply discard a later purchase or pay out a deposit twice.

## Deployment inputs

Use the unchanged `src/CirclePass.sol` compiled with the pinned Foundry profile and dependencies.
The creation bytecode before appending the constructor is 10,424 bytes, SHA-256
`4fdca0e5e781fac5758b238538f60c41bab70c39d235bc696b24bf6f1ab44d57`.
Review the mainnet transaction in the local signing flow. There is no value transfer in the constructor.
A simulation returned 2,058,144 gas. Re-estimate using the current gas price before signing.

| Input | Expected value |
| --- | --- |
| Network | Monad 143 |
| Sender | `0xBEb2836305Ef8a5D8968200e344C8CC709252A45` |
| Sender nonce | 11 |
| Expected CREATE address | `0x3E0F20D250c43A0A513795D0E64e6d2a53060fBA` |
| First argument, token | `0x6Dea2DbD05C2d5d535C861dEcc7d3C13263f93FD` |
| Second argument, owner | `0x39fe23CbFaB7DF7Df07940749596Dc210BAE6D06` |
| Third argument, treasury | `0xBEb2836305Ef8a5D8968200e344C8CC709252A45` |
| Fourth argument, fee (uint16) | 500 basis points |

A nonce change requires checking for a prior deployment and reconciling all pins and the signing domain before
approving another transaction. Verify a successful finalized receipt, its address and its creation input, and run
`python3 -B tool/pass_history.py --readback BLOCK` with the deployment block. It checks the token, owner, treasury,
fee, zero pending changes, seven-day notice, 1,000 bps maximum, 3,650 periods, forever marker and EIP-712 v2 domain.
Confirm the transaction and runtime hash in the deployment record before releasing the app.

## Offline verification

Run `python3 -B -m unittest discover -s tool -p test_pass_history.py` and
`forge test --offline --match-path test/CirclePass.t.sol`.

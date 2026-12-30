# Plugin review cutover

Only the reviewer roster moves on chain. The existing registry's two reviewers start on Monad mainnet with the premium username Safe as owner. The deployer and Safe hold no review rights by default. Keeping the same marketplace data preserves package identities, signed approvals, withdrawals and user choices. This migration requires no transfers or token allowances.

## Before creating the registry

1. Pause review decisions, listing changes and roster changes on the old service. Preserve the marketplace ledger and packages. Run `python3 tool/team_cutover.py /path/to/core/vectors/team_cutover.json` from the contracts repository. The tool reads two public RPCs and compares the public catalog with the frozen core archive. This is a read-only check.
2. Check the relay's private version ledger separately. It should contain exactly the twelve reviewed package tuples and reviewer keys in the archive, ten listed and two superseded, with no retired keys or withdrawals. The two superseded versions are Vault 1.0.0 and Old School RuneScape 1.0.2. An installed copy must still supply its original signature. If anything changed, update the snapshot and tests before proceeding.
3. Run `forge test --offline --match-contract 'TeamUplink.*Test'` and `python3 -B tool/test_team_cutover.py`. The zero-argument `TeamUplinkMainnet` creation bytecode must have SHA-256 `f0120d41ac5a056baf992707677e90ba46416c7a13149a81b170ab47de50f3df`. Recheck gas with the current network price.
4. Use the local deployment workflow on chain 143. The expected sender is `0xBEb2836305Ef8a5D8968200e344C8CC709252A45`, nonce 9, value zero, predicted address `0x5fC4b51cc62a1DD3C6c9d3F69B1703bBF2be659F`. Stop if these differ. If the nonce has been consumed, inspect its receipt before taking any action.

## Before enabling moderation

Run `python3 tool/team_cutover.py /path/to/core/vectors/team_cutover.json --verify-deployed`. Both mainnet providers must return the expected finalized bytecode, Safe owner and two reviewers. This mode needs no old chain. Check existing listings and withdrawals once more. Switch both the relay and app to the verified registry, retaining the existing data directory. Reopen Admin to sign a new delegation. Confirm an existing approved plugin still loads with its original permission choices and that old delegations are refused.

If a check fails, leave publishing paused. An old app cannot verify new signatures or withdrawals, so keep the new review queue closed until supported clients have the new verifier. Once new records exist, keep the ledger intact and fix forward.

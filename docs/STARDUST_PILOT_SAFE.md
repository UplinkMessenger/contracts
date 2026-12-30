# Stardust pilot Safe review

The pilot sells up to **50,000 SDUST once** at **2,000 SDUST per USDC**. At sellout that is 25 USDC gross. Pending rewards come first. This allocation uses the existing 500,000 SDUST shared limit. No daily restock, raised limit, new minter or change of treasury is included. This page gives verification steps. The [allocation template](STARDUST_SALE_ALLOCATION.template.json) and [retired proposal archive](STARDUST_PILOT_PROPOSAL.json) carry no authorization.

## Confirm the accounts

| Role | Monad mainnet, chain ID 143 |
| --- | --- |
| Owner and initial recipient, 2 of 3 Safe | `0x39fe23cbfab7df7df07940749596dc210bae6d06` |
| Existing SDUST token | `0x6Dea2DbD05C2d5d535C861dEcc7d3C13263f93FD` |
| Existing bridge | `0x211f5e951216646Ff25Ab48e36A873085b2863EE` |
| Deployed sale | `0x692b0ff75a7583e01c758421850aa4f7e9583d5b` |
| Reviewed sale runtime Keccak-256 | `0x0f64201c247c3baecd7329ecf6c052ade3e738fe61bfd7d0eba63515c3dc2229` |
| Permanent USDC recipient | `0xBEb2836305Ef8a5D8968200e344C8CC709252A45` |
| One-time bridge voucher ID | `0xb1d50e672f969df7a38c1ab5942fc979f2d3c9a5569942fa451e1659f22dbd77` |

[Safe supports Monad](https://docs.safe.global/supported-networks?service=Transaction+Service). Compare the owners and threshold in the [owner Safe](https://app.safe.global/home?safe=monad:0x39fe23cbfab7df7df07940749596dc210bae6d06) with the public addresses in the preflight. Keep offline backups, encrypted keys, passwords and signatures out of public records. The signers do not have to send MON to the Safe. The account submitting the final transaction pays gas.

## Review a single call

From the contracts repository with Python 3.9+ and Foundry installed, run the [read-only preflight](../tool/stardust_pilot.py). It checks two providers at the same finalized block. It cannot sign or broadcast. All amounts in the output except the whole-token price use base units. The block, UTC time and Safe nonce must be fresh.

```sh
python3 -B tool/stardust_pilot.py status --sale
```

Each action is **one direct CALL with value zero** and zero Safe reimbursement fields. Compare the target, calldata, Safe nonce and digest independently on each signing device. The tool checks the Safe digest against both providers and simulates the underlying call as the Safe. A successful simulation cannot guarantee a subsequent transaction. After every execution, verify its finality, the matching Safe success event, contract events and resulting state before proceeding. If state or nonce changes, stop and review again.

To inspect an unsigned action in [Safe Transaction Builder](https://help.safe.global/articles/4180673514-transaction-builder), append `--builder` to its preflight command and save stdout as a new JSON file. The retired increase from Safe nonce 5 is archived solely for historical verification. Never re-import it. An unsigned import itself does not bind the nonce or expire. Decline a preview involving a batch wrapper, delegatecall, reimbursement, different destination or different Safe digest. Choose the reviewed direct-call signing flow instead. Never sign the same action through two paths.

## Sign in sequence

1. **Cancel the pending increase.** The [previous proposal](https://monadscan.com/tx/0xd9ef9370c2e1967db0b1f09fcf877036e2ec92b39f3f915c80c6149e8c418c70) asked to raise the shared limit to 550,000 SDUST. Never accept or repeat that increase. If the exact proposal is pending and the live limit is 500,000, review `python3 -B tool/stardust_pilot.py restore --sale`. Two Safe owners authorize the bridge call `setLimits(50000000000000000000000,500000000000000000000000)`. This keeps the per-claim maximum at 50,000 and the daily refill at 500,000. It clears that proposal immediately. If already cleared, verify the live values and skip the action. Stop if a different limit or proposal is present.
2. **Check the available budget.** Run `python3 -B tool/stardust_pilot.py status --sale`. Confirm all pending limit fields and pilot status are zero, the 500,000 SDUST bucket is full and the Safe and roles match. Confirm the sale is empty, paused and unactivated and has no scheduled price change. Clear pending user rewards and account for all outstanding liabilities before issuing sale inventory. The grant can temporarily consume 10% of the existing budget. At full capacity, and with no further claims, it takes 8,640 seconds (2 hours 24 minutes) to replenish 50,000 SDUST at the existing refill rate.
3. **Approve one allocation.** Run `python3 -B tool/stardust_pilot.py approve`. Confirm the on-chain UTC month. For December 2026 the direct sale call is `approvePilot(202612)`, selector `0x224b670e`. Confirm the finalized `PilotApproved` event names the exact Safe, ID and 50,000 SDUST. The grant can only authorize that one ID. A rollover before issue requires a newly reviewed approval in the new UTC month and reconciliation of the original ID.
4. **Wait for the monitored issuer.** The issuer must follow its reward-first policy, keep one durable allocation record, check liabilities and bridge room again and submit the one-time claim to the Safe. Confirm `Claimed`, the matching mint transfer, resulting total supply and the Safe balance. If a response is missing, reconcile the original ID before proceeding. Never issue another voucher ID.
5. **Fund the paused sale.** Run `python3 -B tool/stardust_pilot.py deposit --claim "$CLAIM_TX"` with the finalized bridge claim hash. The Safe calls `transfer(sale,50000000000000000000000)` on the SDUST token. Verify the exact Safe debit and sale credit, unchanged token supply from this transfer and no additional deposits. This step moves already issued inventory and may occur after the month of issuance.
6. **Open purchases.** Publish the allocation evidence and verify that the app uses the identical reviewed runtime. Run `python3 -B tool/stardust_pilot.py activate --claim "$CLAIM_TX" --deposit "$DEPOSIT_TX"` with both finalized hashes. The Safe calls `unpause()` (`0x3f4ba83a`) on the sale. Confirm the sale is active with `available()` of 50,000 SDUST before any purchases. Check the first receipts against both asset transfers and the proceeds wallet. A later reimbursement is a separate USDC transfer from that wallet.

## Stop or unwind

If issuance is aborted, stop the issuer and reconcile any outstanding pilot voucher before continuing. Cancelling a pending limit increase does not cancel a valid voucher. If already active, the token guardian or owner can immediately pause the sale. Only the owner can recover unsold stock to the Safe while paused. Never issue a second pilot to compensate for an unexpected transfer or an ambiguous receipt.

The [bridge](../src/StardustBridgeV2.sol) enforces delay and limits. The [sale](../src/StardustSale.sol) enforces the pilot cap after approval. The dedicated accounting and reward reservation remain issuer responsibilities. Run `python3 -B tool/test_stardust_pilot.py` to verify the unsigned fixtures, action encodings, deadlines and receipt checks offline.

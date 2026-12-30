//! Read-only preflight for a proposed Stardust sale allocation.
//! All inputs are whole SDUST except month (YYYY-MM). Round supply, outstanding
//! claims and prior issues UP. Round uncommitted capacity DOWN. Do not count
//! an in-flight allocation again after its claim becomes final.
//! This calculates upper bounds. It cannot approve, fund, mint or sign.
use std::env;
use std::process::ExitCode;

const SUPPLY: u64 = 1_000_000_000;
const RATE: u64 = 2_000;
const PILOT: u64 = 50_000;
const SALE_DAY: u64 = 2_000_000;
const SALE_MONTH: u64 = 60_000_000;
const REWARDS_DAY: u64 = 500_000;
const CLAIM: u64 = 50_000;

#[derive(Clone, Copy)]
struct State {
    // Supply includes every issued, unburned token, including sale inventory.
    supply: u64,
    // Vested/locked and queued rewards plus unissued obligations. Include
    // any existing reward commitment not covered in the supply above.
    obligations: u64,
    // Inventory already in the sale, earmarked in the Safe or en route.
    inventory: u64,
    outstanding: u64, // sale claims reserved but not yet minted
    rolling: u64,     // new sale stock reserved/issued in the preceding 24h
    month: u64,       // new sale stock reserved/issued in this UTC month
    budget: u64,      // approved month ceiling, zero without a matching Safe record
    bridge: u64,      // finalized mintable less all pending vouchers
    capacity: u64,    // actual configured dailyMintCap
    demand: u64,      // remaining demand forecast including existing inventory
}

fn days(month: &str) -> Option<u64> {
    if month.len() != 7 || !month.is_ascii() || month.as_bytes()[4] != b'-' {
        return None;
    }
    let year = month[..4].parse::<u32>().ok()?;
    if !(2026..=9999).contains(&year) {
        return None;
    }
    match &month[5..] {
        "02" if year.is_multiple_of(400) || year.is_multiple_of(4) && !year.is_multiple_of(100) => {
            Some(29)
        }
        "02" => Some(28),
        "04" | "06" | "09" | "11" => Some(30),
        "01" | "03" | "05" | "07" | "08" | "10" | "12" => Some(31),
        _ => None,
    }
}

fn bounds(s: State, month: &str) -> Option<u64> {
    let limit = SALE_MONTH.min(days(month)? * SALE_DAY);
    if s.budget > SALE_MONTH
        || s.month > s.budget
        || s.rolling > SALE_DAY
        || s.capacity > 5_000_000
        || s.bridge > s.capacity
        || s.supply > SUPPLY
        || s.inventory > s.supply
        || s.demand > SUPPLY
    {
        return None;
    }
    let uncommitted = SUPPLY
        .checked_sub(s.supply)?
        .checked_sub(s.obligations)?
        .checked_sub(s.outstanding)?;
    // Never spend the next day's headroom for rewards. No stock comes from
    // unapproved limits, anticipated burns or a forecast of earned fees.
    let max = [
        s.demand
            .saturating_sub(s.inventory)
            .saturating_sub(s.outstanding),
        uncommitted.saturating_sub(REWARDS_DAY),
        s.bridge.saturating_sub(REWARDS_DAY),
        s.capacity.saturating_sub(REWARDS_DAY),
        SALE_DAY - s.rolling,
        limit.min(s.budget).checked_sub(s.month)?,
    ]
    .into_iter()
    .min()?;
    Some(max)
}

fn main() -> ExitCode {
    let args: Vec<_> = env::args().skip(1).collect();
    let usage = "Usage: stardust_budget YYYY-MM supply obligations inventory outstanding rolling month budget bridge capacity demand";
    let Ok(numbers) = args
        .iter()
        .skip(1)
        .map(|v| v.parse::<u64>())
        .collect::<Result<Vec<_>, _>>()
    else {
        eprintln!("{usage}");
        return ExitCode::FAILURE;
    };
    let [
        supply,
        obligations,
        inventory,
        outstanding,
        rolling,
        month,
        budget,
        bridge,
        capacity,
        demand,
    ] = numbers[..]
    else {
        eprintln!("{usage}");
        return ExitCode::FAILURE;
    };
    let state = State {
        supply,
        obligations,
        inventory,
        outstanding,
        rolling,
        month,
        budget,
        bridge,
        capacity,
        demand,
    };
    let Some(stock) = bounds(state, &args[0]) else {
        eprintln!("Inconsistent month, supply, limits or commitments. No allocation.");
        return ExitCode::FAILURE;
    };
    println!("Planning only. No authorization or transaction.");
    println!("Pilot ceiling {PILOT} SDUST. Rate {RATE} SDUST per USDC.");
    println!(
        "Maximum incremental inventory {stock} SDUST across {} claims at most {CLAIM} SDUST each.",
        stock.div_ceil(CLAIM)
    );
    println!(
        "Gross at sellout of incremental stock {}.{:06} USDC.",
        stock / RATE,
        (stock % RATE) * (1_000_000 / RATE)
    );
    ExitCode::SUCCESS
}

#[cfg(test)]
mod tests {
    use super::*;
    fn target() -> State {
        State {
            supply: 98_524,
            obligations: 5_000_000,
            inventory: 0,
            outstanding: 0,
            rolling: 0,
            month: 0,
            budget: SALE_MONTH,
            bridge: 2_500_000,
            capacity: 2_500_000,
            demand: SALE_DAY,
        }
    }
    #[test]
    fn initial_shared_limit_cannot_preserve_reward_headroom_and_issue_stock() {
        assert_eq!(
            bounds(
                State {
                    bridge: REWARDS_DAY,
                    capacity: REWARDS_DAY,
                    ..target()
                },
                "2027-01"
            ),
            Some(0)
        );
    }
    #[test]
    fn no_approval_or_no_unmet_demand_means_no_new_inventory() {
        assert_eq!(
            bounds(
                State {
                    budget: 0,
                    ..target()
                },
                "2027-01"
            ),
            Some(0)
        );
        assert_eq!(
            bounds(
                State {
                    inventory: PILOT,
                    demand: PILOT,
                    ..target()
                },
                "2027-01"
            ),
            Some(0)
        );
        assert_eq!(
            bounds(
                State {
                    budget: PILOT,
                    ..target()
                },
                "2027-01"
            ),
            Some(PILOT)
        );
    }
    #[test]
    fn rolling_and_monthly_budgets_both_bind() {
        assert_eq!(bounds(target(), "2027-01"), Some(SALE_DAY));
        assert_eq!(
            bounds(
                State {
                    rolling: 1_999_999,
                    ..target()
                },
                "2027-02"
            ),
            Some(1)
        );
        assert_eq!(
            bounds(
                State {
                    month: 59_999_999,
                    ..target()
                },
                "2027-03"
            ),
            Some(1)
        );
        assert_eq!(
            bounds(
                State {
                    month: 56_000_000,
                    ..target()
                },
                "2027-02"
            ),
            Some(0)
        );
        assert_eq!(
            bounds(
                State {
                    month: 56_000_000,
                    ..target()
                },
                "2028-02"
            ),
            Some(SALE_DAY)
        );
    }
    #[test]
    fn reserve_headroom_and_never_double_issue_unsettled_allocations() {
        assert_eq!(
            bounds(
                State {
                    bridge: 500_100,
                    ..target()
                },
                "2027-01"
            ),
            Some(100)
        );
        assert_eq!(
            bounds(
                State {
                    demand: 40_000,
                    inventory: 10_000,
                    outstanding: 5_000,
                    month: 5_000,
                    rolling: 5_000,
                    ..target()
                },
                "2027-01"
            ),
            Some(25_000)
        );
        assert_eq!(
            bounds(
                State {
                    supply: 994_499_999,
                    ..target()
                },
                "2027-01"
            ),
            Some(1)
        );
    }
    #[test]
    fn rejects_bad_inputs() {
        assert_eq!(bounds(target(), "2027-13"), None);
        assert_eq!(
            bounds(
                State {
                    budget: 60_000_001,
                    ..target()
                },
                "2027-01"
            ),
            None
        );
        assert_eq!(
            bounds(
                State {
                    obligations: u64::MAX,
                    ..target()
                },
                "2027-01"
            ),
            None
        );
        assert_eq!(
            bounds(
                State {
                    bridge: u64::MAX,
                    ..target()
                },
                "2027-01"
            ),
            None
        );
    }
}

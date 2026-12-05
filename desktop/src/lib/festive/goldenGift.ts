/**
 * Golden Gift (金色礼物补给箱) maths: pity-aware odds for its ship pool and the New Jersey BF
 * Battle Forged branch that replaces Golden ships once every Golden-pool ship is owned.
 */
import type { ContainerId, FestiveSnapshotResponse, GoldenContainerConfig } from "../../types/festive";
import { expectedOpensPerShip } from "./simulatorEngine";

const CONTAINER_IDS: ContainerId[] = ["santas_gift", "santas_mega_gift", "santas_ultra_gift"];

/** Expected opens until the first hit with per-open chance `p`, guaranteed on open `pityLimit`. */
export function expectedOpensPerHit(p: number, pityLimit: number, startPity = 0): number {
  return expectedOpensPerShip(Math.max(0, Math.min(1, p)), Math.max(1, Math.round(pityLimit)), Math.max(0, Math.round(startPity)));
}

/** Chance that one Santa crate's primary slot awards a Golden Gift, per container. */
export function goldenGiftRateByContainer(
  containers: FestiveSnapshotResponse["season"]["containers"]
): Record<ContainerId, number> {
  const out = {} as Record<ContainerId, number>;
  for (const cid of CONTAINER_IDS) {
    const outcomes = containers[cid]?.slots?.[0]?.outcomes ?? [];
    const bp = outcomes
      .filter((o) => o.type === "container" && (o as { container_id?: string }).container_id === "golden_gift")
      .reduce((n, o) => n + (o.weight_bp || 0), 0);
    out[cid] = bp / 10_000;
  }
  return out;
}

/** Cheapest doubloon price per box from the container's doubloon bundles (null when not sold for doubloons). */
export function cheapestDubsPerBox(
  containers: FestiveSnapshotResponse["season"]["containers"],
  cid: ContainerId
): number | null {
  const bundles = (containers[cid] as { doubloon_bundles?: Array<{ count: number; doubloons: number }> })
    ?.doubloon_bundles;
  if (!bundles || bundles.length === 0) return null;
  return Math.min(...bundles.map((b) => b.doubloons / Math.max(1, b.count)));
}

/**
 * Expected ship hits until no standard ship remains, when each hit is golden-variant with
 * probability `goldShare` while golden variants remain (a golden hit doesn't advance the standard pool):
 * H(s,g) = 1 + (1−q)·H(s−1,g) + q·H(s,g−1), H(0,g) = 0, H(s,0) = s.
 */
export function expectedHitsToClearStandard(standard: number, golden: number, goldShare: number): number {
  const q = Math.max(0, Math.min(1, goldShare));
  let prev: number[] = Array.from({ length: golden + 1 }, () => 0); // s = 0
  for (let s = 1; s <= standard; s += 1) {
    const cur: number[] = [s]; // g = 0
    for (let g = 1; g <= golden; g += 1) cur[g] = 1 + (1 - q) * prev[g] + q * cur[g - 1];
    prev = cur;
  }
  return standard <= 0 ? 0 : prev[golden];
}

export interface GoldenGiftOutlook {
  /** Per-open ship chance inside a Golden Gift (before pity). */
  shipChance: number;
  pityLimit: number;
  /** Expected Golden Gifts per ship from a fresh pity counter. */
  giftsPerShip: number;
  standardTotal: number;
  standardRemaining: number;
  goldenTotal: number;
  goldenRemaining: number;
  /** Golden-variant share of a ship hit while standard ships remain (0.01%); 100% once standard is cleared. */
  goldenVariantShare: number;
  newJersey: {
    shipId: number | null;
    nameEn: string;
    nameZh: string;
    owned: boolean;
    /** Battle Forged ship chance per box and its pity. */
    dropChance: number;
    pityLimit: number;
    /** Only reachable after every Golden-pool ship (standard and golden variants) is owned. */
    unlocked: boolean;
    /** Expected Battle Forged boxes until New Jersey BF (from the current BF pity). */
    bfBoxesToShip: number;
  };
  /** Expected Golden Gifts to own every standard Golden-pool ship. */
  giftsToClearStandard: number;
  /** Expected Golden Gifts to own every Golden-pool ship, golden variants included. */
  giftsToClearPool: number;
  /** Expected Golden Gifts to clear the whole Golden pool and then get New Jersey BF (null if owned). */
  giftsToNewJersey: number | null;
  /**
   * Optimistic Santa crates for those Golden Gifts: gifts ÷ nominal drop rate. Forced Santa pity opens
   * can't roll a Golden Gift, so the real count is somewhat higher.
   */
  cratesToNewJersey: Partial<Record<ContainerId, number>>;
  /** Optimistic doubloon cost: the Mega crates above at the cheapest (20-pack) bundle price. */
  megaDubsToNewJersey: number | null;
}

export function computeGoldenGiftOutlook(args: {
  golden: GoldenContainerConfig;
  containers: FestiveSnapshotResponse["season"]["containers"];
  ownedShipIds: ReadonlySet<number>;
  goldenPity?: number;
  battleForgedPity?: number;
}): GoldenGiftOutlook {
  const { golden, containers, ownedShipIds } = args;
  const shipBp = (golden.slots?.[0]?.outcomes ?? [])
    .filter((o) => o.type === "nested_ship_group")
    .reduce((n, o) => n + (o.weight_bp || 0), 0);
  const shipChance = shipBp / 10_000;
  const pityLimit = Math.max(1, golden.guaranteed_ship_at || 10);
  const std = golden.ship_groups.standard?.ship_ids ?? [];
  const gold = golden.ship_groups.golden?.ship_ids ?? [];
  const standardRemaining = std.filter((id) => !ownedShipIds.has(id)).length;
  const goldenRemaining = gold.filter((id) => !ownedShipIds.has(id)).length;
  const stdBp = golden.ship_groups.standard?.weight_bp ?? 0;
  const goldBp = golden.ship_groups.golden?.weight_bp ?? 0;

  const bf = golden.exhaustion_branch;
  const bfShipId = bf?.ship_id ?? null;
  const bfOwned = bfShipId != null && ownedShipIds.has(bfShipId);
  const bfChance = (bf?.ship_drop_bp ?? 5000) / 10_000;
  const bfPityLimit = Math.max(1, bf?.pity_threshold ?? 3);
  const bfBoxesToShip = expectedOpensPerHit(bfChance, bfPityLimit, args.battleForgedPity ?? 0);

  const fresh = expectedOpensPerHit(shipChance, pityLimit, 0);
  const first = expectedOpensPerHit(shipChance, pityLimit, args.goldenPity ?? 0);
  // Expected gifts for H ship hits: the first hit uses the current pity, later ones start fresh (Wald).
  const giftsForHits = (hits: number) => (hits <= 0 ? 0 : first + (hits - 1) * fresh);
  // While standard ships remain a hit is 99.99% standard; once they are gone every hit is a golden
  // variant until those are owned too, and only then does a hit award a Battle Forged box instead.
  const goldShare = stdBp + goldBp > 0 ? goldBp / (stdBp + goldBp) : 0;
  const giftsToClearStandard = giftsForHits(expectedHitsToClearStandard(standardRemaining, goldenRemaining, goldShare));
  const giftsToClearPool = giftsForHits(standardRemaining + goldenRemaining);
  const giftsToNewJersey = bfOwned ? null : giftsForHits(standardRemaining + goldenRemaining + bfBoxesToShip);

  const rates = goldenGiftRateByContainer(containers);
  const cratesToNewJersey: Partial<Record<ContainerId, number>> = {};
  if (giftsToNewJersey != null) {
    for (const cid of CONTAINER_IDS) {
      if (rates[cid] > 0) cratesToNewJersey[cid] = giftsToNewJersey / rates[cid];
    }
  }
  const megaPrice = cheapestDubsPerBox(containers, "santas_mega_gift");
  const megaDubsToNewJersey =
    giftsToNewJersey != null && megaPrice != null && cratesToNewJersey.santas_mega_gift != null
      ? cratesToNewJersey.santas_mega_gift * megaPrice
      : null;

  return {
    shipChance,
    pityLimit,
    giftsPerShip: fresh,
    standardTotal: std.length,
    standardRemaining,
    goldenTotal: gold.length,
    goldenRemaining,
    goldenVariantShare: goldShare,
    newJersey: {
      shipId: bfShipId,
      nameEn: bf?.ship_name_en ?? "New Jersey BF",
      nameZh: bf?.ship_name_en ?? "New Jersey BF",
      owned: bfOwned,
      dropChance: bfChance,
      pityLimit: bfPityLimit,
      unlocked: standardRemaining === 0 && goldenRemaining === 0,
      bfBoxesToShip,
    },
    giftsToClearStandard,
    giftsToClearPool,
    giftsToNewJersey,
    cratesToNewJersey,
    megaDubsToNewJersey,
  };
}

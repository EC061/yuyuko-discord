import { describe, expect, it } from "vitest";
import type { FestiveSnapshotResponse, GoldenContainerConfig } from "../../types/festive";
import {
  computeGoldenGiftOutlook,
  expectedHitsToClearStandard,
  expectedOpensPerHit,
  goldenGiftRateByContainer,
} from "./goldenGift";

const golden = {
  vortex_id: 1, name_zh: "金色礼物补给箱", name_en: "Golden Gift", guaranteed_ship_at: 10,
  duplicate_compensation: { resource: "steel", amount: 1250 },
  exhaustion_branch: {
    name_en: "Battle Forged", ship_name_en: "New Jersey BF", ship_id: 99, pity_threshold: 3,
    ship_drop_bp: 5000, compensation_steel: 2500,
  },
  ship_groups: { standard: { weight_bp: 9999, ship_ids: [1, 2, 3] }, golden: { weight_bp: 1, ship_ids: [11, 12, 13, 14] } },
  slots: [{ slot_index: 0, is_primary: true, outcomes: [
    { type: "nested_ship_group", group: "standard", weight_bp: 1000 },
    { type: "resource", resource: "steel", amount: 3000, weight_bp: 9000 },
  ] }],
} as unknown as GoldenContainerConfig;

const slot = (bp: number) => [{ slot_index: 0, is_primary: true, outcomes: [
  { type: "container", container_id: "golden_gift", amount: 1, weight_bp: bp },
] }];
const containers = {
  santas_gift: { slots: slot(100), doubloon_bundles: [{ count: 1, doubloons: 250 }] },
  santas_mega_gift: { slots: slot(1000), doubloon_bundles: [{ count: 1, doubloons: 1250 }, { count: 20, doubloons: 18750 }] },
  santas_ultra_gift: { slots: slot(2000) },
} as unknown as FestiveSnapshotResponse["season"]["containers"];

describe("goldenGift", () => {
  it("computes pity-aware expected opens", () => {
    expect(expectedOpensPerHit(0.1, 10)).toBeCloseTo((1 - 0.9 ** 10) / 0.1, 6); // ≈ 6.513
    expect(expectedOpensPerHit(0.1, 10, 9)).toBeCloseTo(1, 9);
    expect(expectedOpensPerHit(0.5, 3)).toBeCloseTo(1.75, 6);
    expect(expectedOpensPerHit(0.1, 10, 25)).toBeCloseTo(1, 9); // pity beyond the limit clamps to "next open is guaranteed"
    expect(expectedOpensPerHit(0, 10)).toBe(10); // no base chance: the pity open is the hit
  });

  it("solves the standard-clearing recurrence", () => {
    expect(expectedHitsToClearStandard(0, 4, 0.5)).toBe(0);
    expect(expectedHitsToClearStandard(3, 0, 0.5)).toBe(3);
    // s=1,g=1,q=0.5: H = 1 + 0.5*0 + 0.5*H(1,0)=1 → 1.5
    expect(expectedHitsToClearStandard(1, 1, 0.5)).toBeCloseTo(1.5, 9);
    expect(expectedHitsToClearStandard(3, 4, 0.0001)).toBeCloseTo(3.0003, 4);
  });

  it("reads the Golden Gift drop rate per Santa crate", () => {
    expect(goldenGiftRateByContainer(containers)).toEqual({
      santas_gift: 0.01, santas_mega_gift: 0.1, santas_ultra_gift: 0.2,
    });
  });

  it("walks standard → golden variants → New Jersey BF", () => {
    const fresh = expectedOpensPerHit(0.1, 10);
    const o = computeGoldenGiftOutlook({ golden, containers, ownedShipIds: new Set([1]) });
    expect(o.standardRemaining).toBe(2);
    expect(o.goldenRemaining).toBe(4);
    expect(o.newJersey.unlocked).toBe(false);
    // A golden variant can land before the standard pool empties: slightly more than 2 hits.
    expect(o.giftsToClearStandard).toBeGreaterThan(2 * fresh);
    expect(o.giftsToClearStandard).toBeCloseTo(2 * fresh, 2);
    expect(o.giftsToClearPool).toBeCloseTo(6 * fresh, 6);
    expect(o.giftsToNewJersey).toBeCloseTo((6 + 1.75) * fresh, 6);
    expect(o.cratesToNewJersey.santas_mega_gift).toBeCloseTo(((6 + 1.75) * fresh) / 0.1, 6);
    expect(o.megaDubsToNewJersey).toBeCloseTo((((6 + 1.75) * fresh) / 0.1) * 937.5, 3);

    // Current pity shortens the first hit; owning New Jersey removes the path.
    const pity = computeGoldenGiftOutlook({ golden, containers, ownedShipIds: new Set([1, 2, 3, 11, 12, 13, 14]), goldenPity: 9 });
    expect(pity.newJersey.unlocked).toBe(true);
    expect(pity.giftsToNewJersey).toBeCloseTo(1 + 0.75 * fresh, 6);
    const done = computeGoldenGiftOutlook({ golden, containers, ownedShipIds: new Set([99]) });
    expect(done.newJersey.owned).toBe(true);
    expect(done.giftsToNewJersey).toBeNull();
  });
});

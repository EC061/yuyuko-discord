import { describe, expect, it } from "vitest";
import { earningsSourceLabel, formatFactorPct, formatSignedAmount, humanizeSourceId } from "./earningsLabels";

describe("earningsLabels", () => {
  it("maps known ids and keyword families, humanizes the rest", () => {
    expect(earningsSourceLabel("FIRST_WIN", true)).toBe("首胜");
    expect(earningsSourceLabel("CLAN_SUPPLY_BONUS", false)).toBe("Clan bonus");
    expect(earningsSourceLabel("IDS_CLAN_SUPPLY_REPAIR_DISCOUNT", true)).toBe("军团维修折扣");
    // Premium wins over booster when both keywords are present (fixed precedence)
    expect(earningsSourceLabel("PREMIUM_BOOST_X", true)).toBe("高级账号 · Premium boost x");
    expect(earningsSourceLabel("SIGNAL_ZULU", false)).toBe("Signals · Signal zulu");
    expect(earningsSourceLabel("SOMETHING_NEW", true)).toBe("Something new");
    expect(humanizeSourceId("IDS_")).toBe("?");
  });

  it("formats signed percentages and amounts with full digits", () => {
    expect(formatFactorPct(0.5)).toBe("+50%");
    expect(formatFactorPct(-0.1)).toBe("−10%");
    expect(formatFactorPct(0.033)).toBe("+3.3%");
    expect(formatSignedAmount(1234567)).toBe("+1,234,567");
    expect(formatSignedAmount(-54000)).toBe("−54,000");
    expect(formatSignedAmount(0)).toBe("0");
  });

  it("uses server-resolved in-game names for numeric items and never prints a bare id", () => {
    const names = { "ITEM:4249874352": { en: "Free XP +2,400%", zh: "全局经验+2400%" } };
    expect(earningsSourceLabel("ITEM:4249874352", true, names)).toBe("全局经验+2400%");
    expect(earningsSourceLabel("ITEM:4249874352", false, names)).toBe("Free XP +2,400%");
    expect(earningsSourceLabel("ITEM:999", true, names)).toBe("加成道具");
    expect(earningsSourceLabel("OTHER", true)).toBe("其他加成");
  });
});

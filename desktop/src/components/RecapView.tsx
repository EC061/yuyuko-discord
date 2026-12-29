import React, { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, RefreshCw } from "lucide-react";
import { apiRequest } from "../lib/bridge";
import { modeLabel } from "../lib/matchMode";
import { formatTier, prColor, winRateColor } from "../lib/radarMath";
import { VERDICTS, luckSentence, recapPath, roomTint, sigmaText, type VerdictTone } from "../lib/recap";
import { formatSigned } from "../lib/winEstimate";
import type { Lang } from "../types";
import type { BattleRecap, RecapDay, RecapMatch, RecapMode, RecapTotals } from "../types/recap";

const DAY_OPTIONS = [7, 30, 90] as const;
const TONE_CLASS: Record<VerdictTone, string> = { good: "chip chip-good", bad: "chip chip-danger", neutral: "chip chip-neutral" };

const DAY_GRID = "grid grid-cols-[10rem_4rem_1fr_4.5rem_5rem_4rem] items-center gap-2";
const BATTLE_GRID = "grid grid-cols-[3rem_3rem_1fr_6rem_5rem_3rem_4rem] items-center gap-2";

const outcomeText = (m: RecapMatch, zh: boolean) =>
  m.outcome === "win" ? (zh ? "胜" : "W") : m.outcome === "loss" ? (zh ? "负" : "L") : zh ? "平" : "D";
const outcomeColor = (m: RecapMatch) =>
  m.outcome === "win" ? "var(--friendly)" : m.outcome === "loss" ? "var(--enemy)" : "var(--text-secondary)";
const int = (v: number | null) => (v === null ? "-" : Math.round(v).toLocaleString("en-US"));
const percent = (v: number | null) => (v === null ? "-" : `${v.toFixed(1)}%`);
const shipName = (s: { ship_name_zh: string; ship_name_en: string }, zh: boolean) =>
  (zh ? s.ship_name_zh || s.ship_name_en : s.ship_name_en || s.ship_name_zh) || (zh ? "未知舰艇" : "Unknown ship");

function Tile({ label, value, color, title }: { label: string; value: string; color?: string; title?: string }) {
  return (
    <div className="card px-3 py-2 text-center min-w-0" title={title}>
      <div className="text-[11px] text-[var(--text-secondary)] truncate">{label}</div>
      <div className="text-[18px] font-bold num leading-tight" style={{ color }}>{value}</div>
    </div>
  );
}

function StatCells({ row }: { row: RecapTotals }) {
  return (
    <>
      <td className="px-3 py-1.5 text-right num">{row.battles}</td>
      <td className="px-3 py-1.5 text-right num font-semibold" style={{ color: winRateColor(row.win_rate) }}>{percent(row.win_rate)}</td>
      <td className="px-3 py-1.5 text-right num font-semibold" style={{ color: prColor(row.avg_pr) }}>{int(row.avg_pr)}</td>
      <td className="px-3 py-1.5 text-right num">{int(row.avg_damage)}</td>
      <td className="px-3 py-1.5 text-right num">{row.avg_frags === null ? "-" : row.avg_frags.toFixed(2)}</td>
      <td className="px-3 py-1.5 text-right num">{int(row.avg_base_xp)}</td>
      <td className="px-3 py-1.5 text-right num">{percent(row.survival_rate)}</td>
    </>
  );
}

function StatTable({ title, first, zh, children }: { title: string; first: string; zh: boolean; children: React.ReactNode }) {
  const heads = zh
    ? ["场次", "胜率", "PR", "场均", "击沉", "裸经验", "存活"]
    : ["Games", "WR", "PR", "DMG", "Kills", "Base XP", "Survival"];
  return (
    <section className="card overflow-hidden">
      <div className="card-header"><h3 className="text-[13px] font-semibold">{title}</h3></div>
      <div className="overflow-x-auto">
        <table className="w-full text-[12px]">
          <thead className="text-[11px] text-[var(--text-secondary)]">
            <tr>
              <th className="px-3 py-1.5 text-left font-medium">{first}</th>
              {heads.map((h) => <th key={h} className="px-3 py-1.5 text-right font-medium">{h}</th>)}
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border-color)]">{children}</tbody>
        </table>
      </div>
    </section>
  );
}

const LuckStrip = ({ day, zh, onOpen }: { day: RecapDay; zh: boolean; onOpen: (m: RecapMatch) => void }) => (
  <div className="flex flex-wrap gap-1" data-testid="luck-strip">
    {day.matches.map((m) => {
      const flip = m.verdict === "miracle" || m.verdict === "comeback" ? (zh ? "翻盘" : "Clutch") : m.verdict === "throw" ? (zh ? "翻车" : "Throw") : "";
      const result = outcomeText(m, zh);
      const room = m.room_score === null ? "–" : formatSigned(m.room_score);
      return (
        <button
          key={m.id}
          type="button"
          onClick={() => onOpen(m)}
          className="w-11 text-center cursor-pointer rounded-[5px] hover:outline hover:outline-1 hover:outline-[var(--accent)]"
          aria-label={`${shipName(m, zh)} · ${zh ? "分房" : "Matchup"} ${room} · ${result}${flip ? ` · ${flip}` : ""}`}
          title={`${shipName(m, zh)} · ${zh ? VERDICTS[m.verdict].zh : VERDICTS[m.verdict].en}`}
        >
          <span className="block rounded-t-[5px] py-1 text-[11px] font-semibold num text-[var(--text-primary)]"
            style={{ background: m.room_score === null ? "var(--bg-subtle)" : roomTint(m.room_score) }}>{room}</span>
          <span className="block rounded-b-[5px] py-1 text-[11px] font-bold border-t border-[var(--bg-surface)] bg-[var(--bg-subtle)]"
            style={{ color: outcomeColor(m) }}>{result}</span>
          <span className="block h-4 text-[10px] font-semibold text-[var(--text-secondary)]">{flip}</span>
        </button>
      );
    })}
  </div>
);

export interface RecapPlace {
  days: number;
  /** Selected day; null = the newest. */
  date: string | null;
  mode: RecapMode;
}

interface Props {
  lang: Lang;
  place: RecapPlace;
  onChangePlace: (place: RecapPlace) => void;
  onOpenMatch: (matchId: string) => void;
}

/** Day-by-day recap of recorded random or ranked battles: matchmaking luck against results. */
export const RecapView: React.FC<Props> = ({ lang, place, onChangePlace, onOpenMatch }) => {
  const zh = lang === "zh";
  const { days, date: picked, mode } = place;
  const ranked = mode === "ranked";
  const [recap, setRecap] = useState<BattleRecap | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "error" | "old_server">("loading");
  const requestSeq = useRef(0);

  const load = useCallback(async () => {
    const seq = ++requestSeq.current;
    setState("loading");
    try {
      const res = await apiRequest<BattleRecap>("GET", recapPath(days, mode));
      if (seq !== requestSeq.current) return;
      if (res.status !== 200) throw new Error(`HTTP ${res.status}`);
      // Older servers ignore the mode and answer with random battles.
      if (ranked && res.body.mode !== "ranked") {
        setRecap(null);
        setState("old_server");
        return;
      }
      setRecap(res.body);
      setState("ready");
    } catch (e) {
      if (seq !== requestSeq.current) return;
      console.warn("Failed to load battle recap", e);
      setState("error");
    }
  }, [days, mode, ranked]);

  const show = (next: Partial<RecapPlace>) => {
    setRecap(null);
    setState("loading");
    onChangePlace({ days, mode, date: null, ...next });
  };

  useEffect(() => {
    void load();
    return () => {
      requestSeq.current += 1;
    };
  }, [load]);

  const day = recap?.days.find((d) => d.date === picked) ?? recap?.days[0] ?? null;
  const divisionName = (size: number) => (zh ? ["", "单野", "双排", "三排"][size] : ["", "Solo", "2-Div", "3-Div"][size]) || String(size);

  return (
    <div className="chrome-safe-t h-full overflow-y-auto p-5 space-y-3">
      <div className="flex items-center gap-2">
        <h2 className="text-[16px] font-semibold flex-1">{zh ? "每日复盘" : "Daily Recap"}</h2>
        <div className="segmented" role="group" aria-label={zh ? "战斗类型" : "Battle type"}>
          {(["random", "ranked"] as const).map((m) => (
            <button key={m} type="button" aria-pressed={mode === m} onClick={() => mode !== m && show({ mode: m })}>
              {modeLabel(m, lang)}
            </button>
          ))}
        </div>
        <select className="field !py-1 !px-2 text-[12px]" value={days} onChange={(e) => show({ days: Number(e.target.value) })}
          aria-label={zh ? "时间范围" : "Time range"}>
          {DAY_OPTIONS.map((d) => <option key={d} value={d}>{zh ? `近 ${d} 天` : `Last ${d} days`}</option>)}
        </select>
        <button type="button" className="btn !px-2 !py-1" onClick={() => void load()} disabled={state === "loading"}
          aria-label={zh ? "刷新" : "Refresh"}>
          <RefreshCw className={`w-3.5 h-3.5 ${state === "loading" ? "animate-spin" : ""}`} />
        </button>
      </div>

      {state === "error" && (
        <div className="alert alert-danger" role="alert">{zh ? "加载失败，请重试。" : "Couldn't load the recap. Try again."}</div>
      )}
      {state === "old_server" && (
        <div className="alert" role="alert">{zh ? "服务器还不支持排位复盘，更新后即可使用。" : "This server doesn't support the ranked recap yet."}</div>
      )}
      {state === "loading" && !day && (
        <div className="empty-state py-16" role="status" aria-label={zh ? "加载中" : "Loading"}>
          <Loader2 className="w-4 h-4 animate-spin" />
        </div>
      )}
      {recap && !day && state === "ready" && (
        <div className="empty-state py-16">
          {ranked
            ? zh ? "这段时间没有雷达记录到的排位战。" : "The radar recorded no ranked battles in this period."
            : zh ? "这段时间没有雷达记录到的随机战。" : "The radar recorded no random battles in this period."}
        </div>
      )}

      {recap && day && (
        <>
          <section className="card overflow-hidden" aria-label={zh ? "按天" : "By day"}>
            <div className="max-h-52 overflow-y-auto divide-y divide-[var(--border-color)]">
            <div className={`${DAY_GRID} px-3 py-1.5 text-[11px] text-[var(--text-secondary)] sticky top-0 bg-[var(--bg-surface)]`}>
              <span>{zh ? "日期（早 6 点换天）" : "Day (from 06:00)"}</span>
              <span>{zh ? "场次" : "Battles"}</span>
              <span>{zh ? "平均分房" : "Avg matchup"}</span>
              <span className="text-right">{zh ? "胜率" : "WR"}</span>
              <span className="text-right">{zh ? "场均" : "DMG"}</span>
              <span className="text-right">PR</span>
            </div>
              {recap.days.map((d) => (
                <button key={d.date} type="button" onClick={() => onChangePlace({ days, mode, date: d.date })} aria-pressed={d.date === day.date}
                  className={`${DAY_GRID} w-full px-3 py-2 text-left text-[12px] cursor-pointer ${
                    d.date === day.date ? "bg-[var(--bg-subtle)] font-semibold" : "hover:bg-[var(--bg-subtle)]"}`}>
                  <span className="num">{d.date}</span>
                  <span className="text-[var(--text-secondary)] num">{d.totals.battles}</span>
                  <span className="text-[var(--text-secondary)] num truncate">
                    {d.luck.net_room === null ? "-" : formatSigned(d.luck.net_room)}
                  </span>
                  <span className="text-right num" style={{ color: winRateColor(d.totals.win_rate) }}>{percent(d.totals.win_rate)}</span>
                  <span className="text-right num">{int(d.totals.avg_damage)}</span>
                  <span className="text-right num" style={{ color: prColor(d.totals.avg_pr) }}>{int(d.totals.avg_pr)}</span>
                </button>
              ))}
            </div>
          </section>

          <h3 className="text-[14px] font-semibold num pt-1" data-testid="recap-day">{day.date}</h3>
          <div className="grid grid-cols-5 gap-2">
            <Tile label={zh ? "场次" : "Battles"} value={String(day.totals.battles)} />
            <Tile label={zh ? "胜率" : "Win rate"} value={percent(day.totals.win_rate)} color={winRateColor(day.totals.win_rate)} />
            <Tile label={zh ? "场均伤害" : "Avg damage"} value={int(day.totals.avg_damage)} />
            <Tile label="PR" value={int(day.totals.avg_pr)} color={prColor(day.totals.avg_pr)} />
            <Tile label={zh ? "裸经验" : "Base XP"} value={int(day.totals.avg_base_xp)} />
          </div>

          <section className="card p-3 space-y-2.5">
            <div className="flex items-baseline gap-2">
              <h3 className="text-[13px] font-semibold">{zh ? "分房顺不顺" : "Matchmaking luck"}</h3>
              <span className="meta !text-[var(--text-secondary)]">{zh ? "左旧右新，点一局看详情" : "Oldest to newest. Click a battle to open it."}</span>
            </div>
            <LuckStrip day={day} zh={zh} onOpen={(m) => onOpenMatch(m.id)} />
            {day.luck.battles > 0 && (
              <>
                <p className="text-[12px] text-[var(--text-primary)]">{luckSentence(day.luck, lang, day.totals.battles)}</p>
                <div className="grid grid-cols-4 gap-2">
                  <Tile label={zh ? "平均分房" : "Avg matchup"} value={day.luck.net_room === null ? "-" : formatSigned(day.luck.net_room)} />
                  <Tile label={zh ? "分房波动" : "Swing"} value={day.luck.spread === null ? "-" : String(day.luck.spread)}
                    title={zh ? "离五五开平均差多少" : "Average distance from an even room"} />
                  <Tile label={zh ? "该赢 / 实赢" : "Expected / won"} value={`${day.luck.expected_wins?.toFixed(1) ?? "-"} / ${day.luck.wins}`} />
                  <Tile label={zh ? "超出预期" : "Over expected"} value={sigmaText(day.luck.sigma)}
                    title={zh ? "实际胜场较赛前预判多几个标准差，少于 10 局不算" : "Standard deviations above expected wins. Needs 10 battles."} />
                </div>
              </>
            )}
          </section>

          <section className="card overflow-hidden">
            <div className="card-header"><h3 className="text-[13px] font-semibold">{zh ? "对局" : "Battles"}</h3></div>
            <div className={`${BATTLE_GRID} px-3 py-1.5 text-[11px] text-[var(--text-secondary)] border-b border-[var(--border-color)]`}>
              <span>{zh ? "时间" : "Time"}</span>
              <span>{zh ? "胜负" : "Result"}</span>
              <span>{zh ? "舰船" : "Ship"}</span>
              <span>{zh ? "评价" : "Verdict"}</span>
              <span className="text-right">{zh ? "伤害" : "DMG"}</span>
              <span className="text-right">{zh ? "队内" : "Rank"}</span>
              <span className="text-right">{zh ? "分房" : "Matchup"}</span>
            </div>
            <div className="divide-y divide-[var(--border-color)]">
              {[...day.matches].reverse().map((m) => {
                const v = VERDICTS[m.verdict];
                return (
                  <button key={m.id} type="button" onClick={() => onOpenMatch(m.id)}
                    className={`${BATTLE_GRID} w-full px-3 py-1.5 text-left text-[12px] cursor-pointer hover:bg-[var(--bg-subtle)]`}>
                    <span className="num text-[var(--text-secondary)]">
                      {new Date(m.started_at * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}
                    </span>
                    <span className="font-bold" style={{ color: outcomeColor(m) }}>{outcomeText(m, zh)}</span>
                    <span className="truncate font-medium">
                      <span className="text-[var(--text-secondary)] num mr-1.5">{formatTier(m.ship_tier)}</span>{shipName(m, zh)}
                    </span>
                    <span><span className={TONE_CLASS[v.tone]} title={zh ? v.whyZh : v.whyEn}>{zh ? v.zh : v.en}</span></span>
                    <span className="text-right num">{int(m.damage)}</span>
                    <span className="text-right num text-[var(--text-secondary)]">{m.team_rank === null ? "-" : `#${m.team_rank}`}</span>
                    <span className="text-right num font-semibold">{m.room_score === null ? "–" : formatSigned(m.room_score)}</span>
                  </button>
                );
              })}
            </div>
          </section>

          {!ranked && day.divisions.length > 0 && (
            <StatTable title={zh ? "单野与组队" : "Solo and division"} first={zh ? "模式" : "Mode"} zh={zh}>
              {day.divisions.map((d) => (
                <tr key={d.size}><td className="px-3 py-1.5 font-medium">{divisionName(d.size)}</td><StatCells row={d} /></tr>
              ))}
            </StatTable>
          )}
          <StatTable title={zh ? "单船" : "Ships"} first={zh ? "舰船" : "Ship"} zh={zh}>
            {day.ships.map((s) => (
              <tr key={s.ship_id}>
                <td className="px-3 py-1.5 font-medium whitespace-nowrap">
                  <span className="text-[var(--text-secondary)] num mr-1.5">{formatTier(s.ship_tier)}</span>{shipName(s, zh)}
                </td>
                <StatCells row={s} />
              </tr>
            ))}
          </StatTable>
        </>
      )}
    </div>
  );
};

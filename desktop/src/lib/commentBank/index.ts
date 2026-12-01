import { CLOSERS, HIDDEN_LINES, PENDING_LINES } from "./closers";
import { OPENERS_LOSS } from "./openersLoss";
import { OPENERS_OTHER } from "./openersOther";
import { OPENERS_WIN } from "./openersWin";
import { SHIP_AIRCARRIER } from "./shipAirCarrier";
import { SHIP_BATTLESHIP } from "./shipBattleship";
import { SHIP_CRUISER } from "./shipCruiser";
import { SHIP_DESTROYER } from "./shipDestroyer";
import { SHIP_SUBMARINE } from "./shipSubmarine";
import { TAGS_A } from "./tagsA";
import { TAGS_B } from "./tagsB";
import { TAGS_C } from "./tagsC";
import { TAGS_D } from "./tagsD";
import { TAGS_E } from "./tagsE";
import { TAGS_F } from "./tagsF";
import { TAGS_G } from "./tagsG";
import { TAGS_H } from "./tagsH";
import { TAGS_I } from "./tagsI";
import type { Bucket, Line, Outcome, ShipClass, TagId, Tone } from "./types";

export * from "./types";
export { CLOSERS, HIDDEN_LINES, PENDING_LINES };

export const OPENERS: Record<Outcome, Record<Bucket, Line[]>> = {
  win: OPENERS_WIN,
  loss: OPENERS_LOSS,
  other: OPENERS_OTHER,
};

export const TAG_LINES: Partial<Record<TagId, Line[]>> = {
  ...TAGS_A,
  ...TAGS_B,
  ...TAGS_C,
  ...TAGS_D,
  ...TAGS_E,
  ...TAGS_F,
  ...TAGS_G,
  ...TAGS_H,
  ...TAGS_I,
};

export const SHIP_LINES: Record<ShipClass, Record<Tone, Line[]>> = {
  Destroyer: SHIP_DESTROYER,
  Cruiser: SHIP_CRUISER,
  Battleship: SHIP_BATTLESHIP,
  AirCarrier: SHIP_AIRCARRIER,
  Submarine: SHIP_SUBMARINE,
};

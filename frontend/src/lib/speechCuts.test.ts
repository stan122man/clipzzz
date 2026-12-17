import { expect, it } from "vitest";
import { speechPauseCut } from "./speechCuts";

it("leaves a speech tail rather than cutting 40ms after an estimated word end", () => {
  expect(speechPauseCut(10, 11)).toEqual({ start: 10.2, end: 10.92 });
});
it("does not turn a short pause into a tiny damaging cut", () => {
  expect(speechPauseCut(10, 10.3)).toBeNull();
  expect(speechPauseCut(11, 10)).toBeNull();
  expect(speechPauseCut(NaN, 10)).toBeNull();
});

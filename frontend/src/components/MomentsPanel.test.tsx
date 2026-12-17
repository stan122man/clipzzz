import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import type { Moment, MomentList } from "../types";
import { MomentsPanel, episodeLabel } from "./MomentsPanel";

afterEach(() => vi.restoreAllMocks());

const moment = (overrides: Partial<Moment>): Moment => ({
  id: "mom-1", sourceId: "src-s03e04", sourceName: "Field Notes (2021) - S03E04 - Harrowing (1080p).mkv",
  start: 2382, end: 2492, duration: 110, title: "Farmer Logic: Love Them Twice", kind: "funny", score: 88, rankScore: 97,
  hook: "You have to love them twice", why: "Karin explains farming in one line", evidence: { laughs: 3 }, status: "available",
  ...overrides,
});

const listOf = (moments: Moment[], indexed = 6, unindexed: string[] = ["src-x", "src-y"]): MomentList => ({
  moments, totalMatching: moments.length, coverage: { indexed, unindexed, stale: [], episodes: indexed + unindexed.length },
});

it("labels episodes the way people say them", () => {
  expect(episodeLabel("Field.Notes.S05E08.1080p.WEB.h264-test.mkv")).toBe("S05E08");
  expect(episodeLabel("Ep 451 - A New Idea (feat. Guest) [example0001].mp4")).toBe("Ep 451 - A New Idea (feat. Guest)");
  expect(episodeLabel("bad_car_2.mp4")).toBe("bad car 2");
});

it("ranks unused moments with their evidence and coverage", async () => {
  const listMoments = vi.spyOn(api, "listMoments").mockResolvedValue(listOf([
    moment({}),
    moment({ id: "mom-2", sourceId: "src-s03e03", sourceName: "Field.Notes.S03E03.mkv", title: "Wally the robo-mulcher", rankScore: 95, evidence: { replayPeak: 0.81, chapter: "Harvest" } }),
  ]));
  render(<MomentsPanel onOpenCandidate={() => undefined} profileId="show-field-notes" profileName="Field Notes" />);

  const first = (await screen.findAllByRole("listitem"))[0];
  expect(within(first).getByText("Farmer Logic: Love Them Twice")).toBeInTheDocument();
  expect(within(first).getByText("S03E04")).toBeInTheDocument();
  expect(within(first).getByText("39:42–41:32")).toBeInTheDocument();
  expect(within(first).getByText(/3 laughs/)).toBeInTheDocument();
  expect(screen.getByText(/Replay peak 0.81/)).toBeInTheDocument();
  expect(screen.getByText(/Ranked from 6 of 8 episodes read in full/)).toBeInTheDocument();
  expect(listMoments).toHaveBeenCalledWith("show-field-notes", ["available"], 100);
});

it("makes a clip or marks a moment not funny, and it leaves the unused list", async () => {
  vi.spyOn(api, "listMoments").mockResolvedValue(listOf([moment({}), moment({ id: "mom-2", title: "Second" })]));
  const make = vi.spyOn(api, "makeMomentClip").mockResolvedValue({ candidateId: "clip-9", jobId: "job-9" });
  const mark = vi.spyOn(api, "markMoment").mockResolvedValue();
  render(<MomentsPanel onOpenCandidate={() => undefined} profileId="show-field-notes" profileName="Field Notes" />);
  await screen.findByText("Second");

  fireEvent.click(within(screen.getAllByRole("listitem")[0]).getByText("Make clip"));
  await screen.findByText(/Making “Farmer Logic: Love Them Twice”/);
  expect(make).toHaveBeenCalledWith("mom-1");
  expect(screen.queryByText("Farmer Logic: Love Them Twice")).not.toBeInTheDocument();

  fireEvent.click(within(screen.getAllByRole("listitem")[0]).getByText("Not funny"));
  await waitFor(() => expect(mark).toHaveBeenCalledWith("mom-2", "rejected", "not funny"));
  await waitFor(() => expect(screen.queryByText("Second")).not.toBeInTheDocument());
});

it("opens clipped moments once they are framed and shows the ones still finishing", async () => {
  const listMoments = vi.spyOn(api, "listMoments").mockImplementation(async (_profile, statuses) => statuses?.[0] === "used"
    ? listOf([
      moment({ status: "used", usedBy: { candidateId: "clip-1", clipStatus: "exported", title: "x", finishing: false } }),
      moment({ id: "mom-2", title: "Still framing", status: "used", usedBy: { candidateId: "clip-2", clipStatus: "new", title: "y", finishing: true } }),
    ])
    : listOf([]));
  const open = vi.fn();
  render(<MomentsPanel onOpenCandidate={open} profileId="show-field-notes" profileName="Field Notes" />);
  fireEvent.click(await screen.findByText("Already clipped"));

  await screen.findByText("Still framing");
  expect(screen.getByText("Finishing…")).toBeInTheDocument();
  fireEvent.click(screen.getByText("Open clip"));
  expect(open).toHaveBeenCalledWith("clip-1");
  expect(listMoments).toHaveBeenLastCalledWith("show-field-notes", ["used"], 100);
});

it("offers to read episodes when none have been indexed yet", async () => {
  vi.spyOn(api, "listMoments").mockResolvedValue(listOf([], 0, ["src-a", "src-b", "src-c"]));
  const queue = vi.spyOn(api, "queueMomentIndex").mockResolvedValue(3);
  render(<MomentsPanel onOpenCandidate={() => undefined} profileId="show-interviews" profileName="Interviews" />);

  fireEvent.click(await screen.findByText("Read episodes now"));
  await screen.findByText(/Reading 3 more episodes in the background/);
  expect(queue).toHaveBeenCalledWith("show-interviews");
});

it("filters by episode", async () => {
  vi.spyOn(api, "listMoments").mockResolvedValue(listOf([
    moment({}),
    moment({ id: "mom-2", sourceId: "src-s05e08", sourceName: "Field.Notes.S05E08.mkv", title: "Sheep hater" }),
  ]));
  render(<MomentsPanel onOpenCandidate={() => undefined} profileId="show-field-notes" profileName="Field Notes" />);
  await screen.findByText("Sheep hater");

  fireEvent.change(screen.getByLabelText("Filter moments by episode"), { target: { value: "src-s05e08" } });
  expect(screen.queryByText("Farmer Logic: Love Them Twice")).not.toBeInTheDocument();
  expect(screen.getByText("Sheep hater")).toBeInTheDocument();
});

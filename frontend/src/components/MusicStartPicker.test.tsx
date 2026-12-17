import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MusicStartPicker } from "./MusicStartPicker";

const track = { asset: "C:/cache/broll/my song.mp3", name: "Song", start: 10, end: 20, asset_start: 0, volume: .2 };
afterEach(() => vi.restoreAllMocks());

it("accepts song timestamps and seconds without changing clip placement", () => {
  const onChange = vi.fn();
  render(<MusicStartPicker track={track} onChange={onChange} />);
  const input = screen.getByLabelText("Start song at");
  fireEvent.change(input, { target: { value: "1:30.5" } }); fireEvent.blur(input);
  expect(onChange).toHaveBeenLastCalledWith(90.5);
  fireEvent.change(input, { target: { value: "42" } }); fireEvent.blur(input);
  expect(onChange).toHaveBeenLastCalledWith(42);
  expect(track.start).toBe(10);
});

it("rejects invalid and out-of-song times without resetting saved music", () => {
  const onChange = vi.fn();
  render(<MusicStartPicker track={track} onChange={onChange} />);
  const audio = screen.getByLabelText("Choose song starting point") as HTMLAudioElement;
  Object.defineProperty(audio, "duration", { value: 120 }); fireEvent.loadedMetadata(audio);
  const input = screen.getByLabelText("Start song at");
  for (const value of ["", "-2", "1:75", "NaN", "2:00", "300"]) {
    fireEvent.change(input, { target: { value } }); fireEvent.blur(input);
    expect(screen.getByRole("alert")).toBeInTheDocument();
  }
  expect(onChange).not.toHaveBeenCalled();
});

it("uses an auditioned point and follows restored/undone offsets", () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const onChange = vi.fn();
  const view = render(<MusicStartPicker track={{ ...track, asset_start: 12 }} onChange={onChange} />);
  const audio = screen.getByLabelText("Choose song starting point") as HTMLAudioElement;
  expect(audio.src).toContain("/api/broll/my%20song.mp3");
  Object.defineProperty(audio, "duration", { value: 180 });
  Object.defineProperty(audio, "readyState", { value: 1 });
  fireEvent.loadedMetadata(audio); expect(audio.currentTime).toBe(12);
  audio.currentTime = 81.5; fireEvent.seeked(audio);
  fireEvent.click(screen.getByRole("button", { name: "Use this point · 1:21.5" }));
  expect(onChange).toHaveBeenLastCalledWith(81.5);
  view.rerender(<MusicStartPicker track={{ ...track, asset_start: 25 }} onChange={onChange} />);
  expect(screen.getByLabelText("Start song at")).toHaveValue("0:25.0");
  expect(audio.currentTime).toBe(25);
});

it("does not round an existing split offset just by focusing the field", () => {
  const onChange = vi.fn();
  render(<MusicStartPicker track={{ ...track, asset_start: 12.345 }} onChange={onChange} />);
  fireEvent.blur(screen.getByLabelText("Start song at"));
  expect(onChange).not.toHaveBeenCalled();
});

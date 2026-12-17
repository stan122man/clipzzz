import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { PlaybackHealth } from "./PlaybackHealth";

vi.mock("../api", () => ({ api: { playbackInfo: vi.fn(), createSourceProxy: vi.fn(), job: vi.fn(), jobAction: vi.fn() } }));
afterEach(() => { vi.clearAllMocks(); vi.useRealTimers(); });
const info = { optimized: false, proxy_ready: true, audio_playable: true, audio_codec: "aac", media_url: "/old", message: "Older preview" };
describe("PlaybackHealth", () => {
  it("offers an explicit upgrade without changing anything merely by opening the editor", async () => {
    vi.mocked(api.playbackInfo).mockResolvedValue(info);
    vi.mocked(api.createSourceProxy).mockResolvedValue({id:"job", type:"process",label:"Preparing",status:"queued",progress:0});
    const video = document.createElement("video"); vi.spyOn(video,"pause").mockImplementation(() => {});
    render(<PlaybackHealth sourceId="src" mediaUrl="/old" videoRef={{current:video}} />);
    const button = await screen.findByRole("button",{name:"Optimise playback"});
    expect(api.createSourceProxy).not.toHaveBeenCalled();
    fireEvent.click(button);
    await waitFor(() => expect(api.createSourceProxy).toHaveBeenCalledWith("src"));
    expect(video.pause).toHaveBeenCalledOnce();
  });
  it("reports repeated seeks and buffering rather than hiding them behind zero dropped frames", async () => {
    vi.useFakeTimers();
    vi.mocked(api.playbackInfo).mockResolvedValue(info);
    const video = document.createElement("video");
    await act(async () => { render(<PlaybackHealth sourceId="src" mediaUrl="/old" videoRef={{current:video}} />); });
    fireEvent.click(screen.getByRole("button", { name: "Playback" }));
    fireEvent.seeking(video); fireEvent.waiting(video);
    await act(async () => { await vi.advanceTimersByTimeAsync(200); });
    fireEvent.seeked(video); fireEvent.playing(video);
    fireEvent.seeking(video); fireEvent.seeked(video);
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(screen.getByText(/Seeks: 2/)).toHaveTextContent("Longest seek: 200 ms");
    expect(screen.getByText(/Seeks: 2/)).toHaveTextContent("Buffer waits: 1");
  });
  it("refreshes the versioned media only after successful completion", async () => {
    vi.useFakeTimers();
    vi.mocked(api.playbackInfo).mockResolvedValueOnce(info).mockResolvedValue({...info,optimized:true,media_url:"/new?v=3"});
    vi.mocked(api.createSourceProxy).mockResolvedValue({id:"job",type:"process",label:"Preparing",status:"queued",progress:0});
    vi.mocked(api.job).mockResolvedValue({id:"job",type:"process",label:"Ready",status:"completed",progress:1});
    const ready=vi.fn();
    await act(async () => { render(<PlaybackHealth sourceId="src" mediaUrl="/old" videoRef={createRef<HTMLVideoElement>()} onMediaReady={ready} />); });
    await act(async () => { fireEvent.click(screen.getByRole("button",{name:"Optimise playback"})); });
    expect(ready).not.toHaveBeenCalled();
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(ready).toHaveBeenCalledWith("/new?v=3");
    expect(screen.queryByRole("button",{name:"Optimise playback"})).not.toBeInTheDocument();
  });
  it("builds a preview copy by itself when the original's Dolby sound cannot play, and says so", async () => {
    const silent = { optimized: false, proxy_ready: false, audio_playable: false, audio_codec: "eac3", media_url: "/orig", message: "" };
    vi.mocked(api.playbackInfo).mockResolvedValue(silent);
    vi.mocked(api.createSourceProxy).mockResolvedValue({id:"job",type:"process",label:"Preparing",status:"running",progress:0.4});
    vi.mocked(api.job).mockResolvedValue({id:"job",type:"process",label:"Preparing",status:"running",progress:0.4});
    await act(async () => { render(<PlaybackHealth sourceId="src" mediaUrl="/orig" videoRef={createRef<HTMLVideoElement>()} />); });
    await waitFor(() => expect(api.createSourceProxy).toHaveBeenCalledWith("src"));
    expect(api.createSourceProxy).toHaveBeenCalledTimes(1);
    expect(await screen.findByRole("status")).toHaveTextContent("No sound yet. This episode's EAC3 sound can't play in the editor. Building a preview copy with sound · 40%");
  });
  it("hides the no-sound notice while a smooth preview with sound is playing", async () => {
    vi.mocked(api.playbackInfo).mockResolvedValue({ optimized: false, proxy_ready: false, audio_playable: false, audio_codec: "eac3", media_url: "/orig", message: "" });
    vi.mocked(api.createSourceProxy).mockResolvedValue({id:"job",type:"process",label:"Preparing",status:"queued",progress:0});
    await act(async () => { render(<PlaybackHealth sourceId="src" mediaUrl="/edit-preview" videoRef={createRef<HTMLVideoElement>()} preparedActive />); });
    await waitFor(() => expect(api.createSourceProxy).toHaveBeenCalledWith("src"));
    expect(screen.queryByText(/No sound yet/)).not.toBeInTheDocument();
  });
  it("keeps quiet and offers the manual button when the automatic build cannot start", async () => {
    vi.mocked(api.playbackInfo).mockResolvedValue({ optimized: false, proxy_ready: false, audio_playable: false, audio_codec: "ac3", media_url: "/orig", message: "" });
    vi.mocked(api.createSourceProxy).mockRejectedValue(new Error("this source already has an active candidates job"));
    await act(async () => { render(<PlaybackHealth sourceId="src" mediaUrl="/orig" videoRef={createRef<HTMLVideoElement>()} />); });
    expect(await screen.findByRole("status")).toHaveTextContent("Use Optimise playback to build a preview copy with sound.");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button",{name:"Optimise playback"})).toBeInTheDocument();
  });
  it("waits for a pause before swapping in a finished copy", async () => {
    vi.useFakeTimers();
    vi.mocked(api.playbackInfo).mockResolvedValueOnce({ optimized: false, proxy_ready: false, audio_playable: false, audio_codec: "eac3", media_url: "/orig", message: "" }).mockResolvedValue({...info,optimized:true,media_url:"/proxy?v=2"});
    vi.mocked(api.createSourceProxy).mockResolvedValue({id:"job",type:"process",label:"Preparing",status:"running",progress:0.5});
    vi.mocked(api.job).mockResolvedValue({id:"job",type:"process",label:"Ready",status:"completed",progress:1});
    const video = document.createElement("video"); Object.defineProperty(video, "paused", { configurable: true, value: false });
    const ready=vi.fn();
    await act(async () => { render(<PlaybackHealth sourceId="src" mediaUrl="/orig" videoRef={{current:video}} onMediaReady={ready} />); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(ready).not.toHaveBeenCalled();
    fireEvent.pause(video);
    expect(ready).toHaveBeenCalledWith("/proxy?v=2");
  });
});

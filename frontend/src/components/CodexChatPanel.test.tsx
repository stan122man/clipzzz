import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CodexChatPanel, groupChatItems } from "./CodexChatPanel";
import type { ClipTemplate, Profile } from "../types";

const profiles: Profile[] = [
  { id: "show-interviews", name: "Interviews Clips", defaultTemplateId: "template-interviews" },
  { id: "show-farm", name: "Field Notes Clips", defaultTemplateId: "template-farm" },
];

const templates: ClipTemplate[] = [
  { id: "template-interviews", profileId: "show-interviews", slug: "interviews", name: "Interviews Pink", config: {} },
  { id: "template-farm", profileId: "show-farm", slug: "farm", name: "Farm Green", config: {} },
];

it("groups consecutive framing polls without merging different jobs or hiding messages", () => {
  const poll = {kind:"tool" as const, name:"get_astra_framing_status", done:true, jobId:"a"};
  const items = [poll, {...poll,done:false}, {...poll,jobId:"b"}, {kind:"text" as const,text:"Update"}, poll];
  expect(groupChatItems(items)).toEqual([{...poll,count:2,done:false},items[2],items[3],poll]);
  expect(items[0]).not.toHaveProperty("count");
});

it("groups polls of a framing pass run by the selected model the same way", () => {
  const poll = {kind:"tool" as const, name:"get_visual_framing_status", done:true, jobId:"a"};
  expect(groupChatItems([poll, {...poll,done:false}, poll])).toEqual([{...poll,count:3,done:false}]);
});

it("restores a noisy failed chat as one progress chip and collapsed diagnostics", async () => {
  const session={id:"failed",profile_id:"show-interviews",template_id:"template-interviews",title:"Interrupted edit",model:"gpt-5.6-sol",updated_at:"2026-09-09"};
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url=String(input);
    if(url.endsWith("/agent/codex/status")) return jsonResponse({configured:true,model:"gpt-5.6-sol"});
    if(url.includes("/agent/codex/sessions?")) return jsonResponse([session]);
    if(url.endsWith("/agent/codex/sessions/failed")) return jsonResponse({...session,messages:[{role:"assistant",content:[
      ...Array.from({length:100},()=>({type:"tool_use",name:"get_astra_framing_status",input:{job_id:"a"}})),
      {type:"text",text:'Codex could not complete that edit: Codex process closed stdout. stderr_tail={"message":"request timed out"}'},
    ]}]});
    throw new Error(url);
  }));
  render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} open profiles={profiles} templates={templates} />);
  expect(await screen.findByText("Waiting for Astra visual editing · 100 checks")).toBeInTheDocument();
  expect(document.querySelectorAll(".codex-tool-chip")).toHaveLength(1);
  expect(screen.getByText(/Saved edits are still available/)).toBeInTheDocument();
  expect(screen.getByText("Technical details").closest("details")).not.toHaveAttribute("open");
  fireEvent.click(screen.getByText("Technical details"));
});

function jsonResponse(payload: unknown): Response {
  return { ok: true, json: async () => payload } as Response;
}

afterEach(() => vi.unstubAllGlobals());

describe("CodexChatPanel", () => {
  it.each(["current", "legacy", "index"])("keeps %s background work out of user bubbles, history and fresh chat", async variant => {
    const index = variant === "index";
    const prefix = index ? "Moment index" : "Auto Clip";
    const label = (index ? "Find moments" : "Auto Clip") + " · Episode 2.1";
    const prompt = prefix + " — Episode 2.1 [abcdefghijk].mp4. Work only on source ID src-secret. Private rules and clip examples";
    const activity = variant === "current" ? { type: "text", text: label, activity: "auto_clip" } : { type: "text", text: prompt };
    const session = { id: "background", profile_id: profiles[0].id, template_id: templates[0].id, model: "claude-opus",
      title: variant === "current" ? label : prompt.slice(0, 80), updated_at: "2026-12-18", context_tokens: 100000 };
    const user = "Auto Clip — can you change the framing?";
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true, model: "claude-opus" });
      if (url.includes("/agent/codex/sessions?")) return jsonResponse([session]);
      if (url.endsWith("/agent/codex/sessions/background")) return jsonResponse({ ...session, messages: [
        { role: "user", content: [activity] },
        { role: "assistant", content: [{ type: "tool_use", name: "get_moment_index" },
          ...Array.from({ length: 32 }, () => ({ type: "tool_use", name: "get_transcript" })),
          { type: "text", text: "Selected three clips." }] },
        { role: "user", content: [{ type: "text", text: user }] },
      ] });
      throw new Error(url);
    }));
    const { container } = render(<CodexChatPanel activeProfileId={profiles[0].id} brandTemplateId={templates[0].id}
      inline onActivity={vi.fn()} open profiles={profiles} templates={templates} />);
    expect(await screen.findByText("Selected three clips.")).toBeInTheDocument();
    expect(container.querySelector(".codex-activity")).toHaveTextContent(label);
    expect(screen.getAllByText("Reading the transcript")).toHaveLength(1);
    expect(container.querySelectorAll(".codex-user")).toHaveLength(1);
    expect(screen.getByText(user)).toBeInTheDocument();
    expect(container.innerHTML).not.toMatch(/Work only|src-secret|Private rules|get_moment_index/);
    fireEvent.click(screen.getByRole("button", { name: "Continue in fresh chat" }));
    const handoff = (container.querySelector("textarea") as HTMLTextAreaElement).value;
    expect(handoff).toContain(user);
    expect(handoff).toContain(label);
    expect(handoff).not.toMatch(/Work only|src-secret|Private rules|User: Auto Clip ·/);
  });

  it("shows an active import's finished reply without reloading Studio or losing the draft", async () => {
    const session = { id: "working", profile_id: profiles[0].id, template_id: templates[0].id,
      title: "Auto Clip · Episode", updated_at: "2026-12-18", model: "claude-opus" };
    const activity = { role: "user", content: [{ type: "text", activity: "auto_clip", text: session.title }] };
    let reads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true, model: "claude-opus" });
      if (url.includes("/agent/codex/sessions?")) return jsonResponse([session]);
      if (url.endsWith("/agent/codex/sessions/working")) {
        if (++reads === 1) return jsonResponse({ ...session, activity_pending: true, messages: [activity] });
        return jsonResponse({ ...session, messages: [activity, { role: "assistant", content: [{ type: "text", text: "Two moments found." }] }] });
      }
      throw new Error(url);
    }));
    const { container } = render(<CodexChatPanel activeProfileId={profiles[0].id} brandTemplateId={templates[0].id}
      inline onActivity={vi.fn()} open profiles={profiles} templates={templates} />);
    await screen.findByText("Finding moments…");
    const field = container.querySelector("textarea")!;
    fireEvent.change(field, { target: { value: "Change the font" } });
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    await screen.findByText("Two moments found.", {}, { timeout: 4500 });
    expect(field).toHaveValue("Change the font");
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    expect(screen.queryByText("Finding moments…")).not.toBeInTheDocument();
    expect(reads).toBe(2);
  });

  it("selects slow history immediately while another chat streams and ignores a late selection response", async () => {
    const sessions=[{id:"running",profile_id:"show-interviews",template_id:"template-interviews",title:"Running edit",model:"gpt-6-astra",updated_at:"2026-09-15"},{id:"other",profile_id:"show-interviews",template_id:"template-interviews",title:"Other chat",model:"gpt-6-astra",updated_at:"2026-09-14"}];
    let resolveOther!: (r:Response)=>void;
    let stream!: ReadableStreamDefaultController<Uint8Array>;
    const encoder=new TextEncoder();
    vi.stubGlobal("fetch",vi.fn(async(input:RequestInfo | URL)=>{
      const url=String(input);
      if(url.endsWith("/agent/codex/status")) return jsonResponse({configured:true});
      if(url.includes("/agent/codex/sessions?")) return jsonResponse(sessions);
      if(url.endsWith("/agent/codex/sessions/running")) return jsonResponse({...sessions[0],messages:[{role:"assistant",content:[{type:"text",text:"Existing running chat"}]}]});
      if(url.endsWith("/agent/codex/sessions/other")) return new Promise<Response>(resolve=>{resolveOther=resolve;});
      if(url.endsWith("/agent/codex/chat")) return new Response(new ReadableStream({start(c){stream=c;}}));
      throw new Error(url);
    }));
    const complete=vi.fn();
    render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} onTurnComplete={complete} open profiles={profiles} templates={templates}/>);
    await screen.findByText("Existing running chat");
    fireEvent.change(screen.getByRole("textbox"),{target:{value:"Keep framing"}});
    fireEvent.click(screen.getByRole("button",{name:"Send"}));
    await waitFor(()=>expect(stream).toBeDefined());
    const history=screen.getByRole("complementary",{name:"Conversation history"});
    fireEvent.click(within(history).getByRole("button",{name:/^Other chat/}));
    expect(await screen.findByRole("status")).toHaveTextContent("Loading conversation");
    expect(within(history).getByRole("button",{name:/^Other chat/}).closest(".codex-session-row")).toHaveClass("active");
    fireEvent.click(within(history).getByRole("button",{name:/^Running edit/}));
    await act(async()=>{resolveOther(jsonResponse({...sessions[1],messages:[{role:"assistant",content:[{type:"text",text:"Other history arrived late"}]}]}));});
    expect(screen.getByText("Existing running chat")).toBeInTheDocument();
    expect(screen.queryByText("Other history arrived late")).toBeNull();
    expect(complete).not.toHaveBeenCalled();
    fireEvent.click(within(history).getByRole("button",{name:/^Other chat/}));
    await act(async()=>{resolveOther(jsonResponse({...sessions[1],messages:[{role:"assistant",content:[{type:"text",text:"Other history ready"}]}]}));});
    expect(await screen.findByText("Other history ready")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toBeEnabled();
    fireEvent.change(screen.getByRole("textbox"),{target:{value:"My unsent draft"}});
    await act(async()=>{stream.enqueue(encoder.encode('data: {"type":"text","delta":"Framing still working"}\n\n'));});
    expect(screen.getByRole("textbox")).toHaveValue("My unsent draft");
    expect(screen.queryByText("Framing still working")).toBeNull();
    fireEvent.click(within(history).getByRole("button",{name:/^Running edit/}));
    expect(await screen.findByText("Framing still working")).toBeInTheDocument();
    await act(async()=>{stream.close();});
    await waitFor(()=>expect(complete).toHaveBeenCalledTimes(1));
    fireEvent.click(within(history).getByRole("button",{name:/^Other chat/}));
    expect(screen.getByRole("textbox")).toHaveValue("My unsent draft");
  });
  it("shows Stories before its first chat and starts it under the existing Stories template", async () => {
    const stories = { id: "show-folder-storiess", name: "Storiess", defaultTemplateId: "stories-template" };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true });
      if (url.includes("/agent/codex/sessions?")) return jsonResponse([]);
      throw new Error(url);
    }));
    const change = vi.fn();
    const props = { activeProfileId: "show-interviews", brandTemplateId: "template-interviews", inline: true, onActivity: vi.fn(), onProfileChange: change, open: true, profiles: [...profiles, stories], templates };
    const { rerender } = render(<CodexChatPanel {...props} />);
    const composer = await screen.findByPlaceholderText("Message Codex about Interviews Clips…");
    fireEvent.change(composer, { target: { value: "Keep my old draft" } });
    fireEvent.click(screen.getByRole("button", { name: "Start Storiess chat" }));
    expect(change).toHaveBeenCalledWith(stories.id);
    rerender(<CodexChatPanel {...props} activeProfileId={stories.id} brandTemplateId={stories.defaultTemplateId} />);
    await waitFor(() => expect(screen.getByPlaceholderText("Message Codex about Storiess…")).toHaveValue(""));
    rerender(<CodexChatPanel {...props} />);
    await waitFor(() => expect(screen.getByPlaceholderText("Message Codex about Interviews Clips…")).toHaveValue("Keep my old draft"));
  });
  it("blocks rapid duplicate sends and restores only a safely reconnected request", async () => {
    let finish: ((response: Response) => void) | undefined;
    const requests: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) return jsonResponse({configured:true});
      if (url.includes("/agent/codex/sessions?")) return jsonResponse([]);
      if (url.endsWith("/agent/codex/chat")) {
        requests.push(JSON.parse(String(init?.body)));
        return new Promise<Response>((resolve) => { finish = resolve; });
      }
      throw new Error(url);
    }));
    render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} open profiles={profiles} templates={templates} />);
    const composer = await screen.findByPlaceholderText("Message Codex about Interviews Clips…");
    await waitFor(() => expect(composer).toBeEnabled());
    fireEvent.change(composer, {target:{value:"Move tennis to second"}});
    const form = composer.closest("form")!;
    act(() => {
      form.dispatchEvent(new Event("submit", {bubbles:true,cancelable:true}));
      form.dispatchEvent(new Event("submit", {bubbles:true,cancelable:true}));
    });
    expect(requests).toHaveLength(1);
    await act(async () => finish!(new Response('data: {"type":"error","message":"Fresh connection ready. No edit was run. Press Send again.","retryable":true}\n\ndata: {"type":"done"}\n\n')));
    await waitFor(() => expect(composer).toHaveValue("Move tennis to second"));
    expect(screen.getByText(/Fresh connection ready/)).toBeInTheDocument();
    expect(requests).toHaveLength(1); // Restoring text never auto-replays it.
    expect(screen.getByRole("button",{name:"Send"})).toBeEnabled();
    fireEvent.submit(form);
    expect(requests).toHaveLength(2);
    await act(async () => finish!(new Response('data: {"type":"error","message":"An edit partly completed; inspect it first."}\n\ndata: {"type":"done"}\n\n')));
    await waitFor(() => expect(composer).toBeEnabled());
    expect(composer).toHaveValue("");
  });

  it("sends and remembers Astra without changing the selected show or template", async () => {
    window.localStorage.clear();
    const requests: Record<string, unknown>[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true, engine: "chatgpt", model: "gpt-5.6-sol" });
      if (url.includes("/agent/codex/sessions?")) return jsonResponse([]);
      if (url.endsWith("/agent/codex/chat")) {
        requests.push(JSON.parse(String(init?.body)));
        return new Response('data: {"type":"done"}\n\n');
      }
      throw new Error(`Unexpected fetch: ${url}`);
    }));
    const props = { activeProfileId: "show-interviews", brandTemplateId: "template-interviews", inline: true, onActivity: vi.fn(), open: true, profiles, templates };
    const view = render(<CodexChatPanel {...props} />);
    await screen.findByPlaceholderText("Message Codex about Interviews Clips…");
    const picker = screen.getByRole("button", { name: "Studio clipping model" });
    // The plan's default arrives as a concrete ID and is shown as its always-newest family.
    expect(picker).toHaveAttribute("data-value", "gpt-sol");
    fireEvent.click(picker);
    fireEvent.mouseEnter(screen.getByRole("menuitem", { name: /OpenAI/i }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: /GPT Astra/i }));
    fireEvent.change(screen.getByPlaceholderText("Message Codex about Interviews Clips…"), { target: { value: "Make five clips in the saved style" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]).toMatchObject({ model: "gpt-astra", profile_id: "show-interviews", template_id: "template-interviews" });
    await waitFor(() => expect(picker).toBeEnabled());
    expect(window.localStorage.getItem("stanley.codex.defaultModel")).toBe("gpt-astra");
    view.unmount();
    const again = render(<CodexChatPanel {...props} />);
    expect(screen.getByRole("button", { name: "Studio clipping model" })).toHaveAttribute("data-value", "gpt-astra");
    again.unmount();
    // A choice saved by an older version moves onto its family and is saved back.
    window.localStorage.setItem("stanley.codex.defaultModel", "gpt-5.6-terra");
    render(<CodexChatPanel {...props} />);
    expect(screen.getByRole("button", { name: "Studio clipping model" })).toHaveAttribute("data-value", "gpt-terra");
    expect(window.localStorage.getItem("stanley.codex.defaultModel")).toBe("gpt-terra");
    window.localStorage.clear();
  });

  it.each([["claude-opus", "Claude Opus 5.5 (Anthropic)"], ["claude-fable", "Claude Fable 5.2 (Anthropic best)"]])("offers %s with the live newest label and sends with it", async (id, label) => {
    window.localStorage.clear();
    const requests: Record<string, unknown>[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true, codex_configured: true, claude_configured: true, engine: "chatgpt", model: "gpt-sol", models: [
        { id: "gpt-sol", label: "GPT Sol 6.1 (balanced)", provider: "chatgpt" },
        { id: "claude-fable", label: "Claude Fable 5.2 (Anthropic best)", provider: "claude" },
        { id: "claude-opus", label: "Claude Opus 5.5 (Anthropic)", provider: "claude" },
      ] });
      if (url.includes("/agent/codex/sessions?")) return jsonResponse([]);
      if (url.endsWith("/agent/codex/chat")) {
        requests.push(JSON.parse(String(init?.body)));
        return new Response('data: {"type":"done"}\n\n');
      }
      throw new Error(`Unexpected fetch: ${url}`);
    }));
    render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} open profiles={profiles} templates={templates} />);
    await screen.findByPlaceholderText("Message Codex about Interviews Clips…");
    const picker = screen.getByRole("button", { name: "Studio clipping model" });
    fireEvent.click(picker);
    fireEvent.mouseEnter(await screen.findByRole("menuitem", { name: /Claude/i }));
    const option = await screen.findByRole("menuitemradio", { name: new RegExp(label.split(" (")[0]) });
    expect(option).toHaveAttribute("title", label);
    fireEvent.click(option);
    fireEvent.change(screen.getByPlaceholderText("Message Claude about Interviews Clips…"), { target: { value: "Tighten the opening" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]).toMatchObject({ model: id, profile_id: "show-interviews" });
    await waitFor(() => expect(picker).toBeEnabled());
    expect(window.localStorage.getItem("stanley.codex.defaultModel")).toBe(id);
    window.localStorage.clear();
  });

  it("shows chat history grouped by show and brand template", async () => {
    const sessions = [
      { id: "interviews-chat", profile_id: "show-interviews", template_id: "template-interviews", title: "Fix the podcast framing", model: "gpt-5.6-sol", updated_at: "2026-08-27T10:00:00Z" },
      { id: "farm-chat", profile_id: "show-farm", template_id: "template-farm", title: "Split the donkey scene", model: "gpt-5.6-sol", updated_at: "2026-08-27T09:00:00Z" },
    ];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true, engine: "chatgpt", model: "gpt-5.6-sol" });
      if (url.includes("/agent/codex/sessions?")) return jsonResponse(sessions);
      if (url.endsWith("/agent/codex/sessions/interviews-chat")) return jsonResponse({ ...sessions[0], messages: [] });
      throw new Error(`Unexpected fetch: ${url}`);
    }));

    render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} open profiles={profiles} templates={templates} />);

    const history = await screen.findByRole("complementary", { name: "Conversation history" });
    expect(within(history).getByText("Interviews Clips")).toBeInTheDocument();
    expect(within(history).getByText("Interviews Pink")).toBeInTheDocument();
    expect(within(history).getByText("Fix the podcast framing")).toBeInTheDocument();
    expect(within(history).getByText("Field Notes Clips")).toBeInTheDocument();
    expect(within(history).getByText("Farm Green")).toBeInTheDocument();
    expect(within(history).getByText("Split the donkey scene")).toBeInTheDocument();
  });

  it("keeps one chat running while a second conversation starts", async () => {
    const encoder = new TextEncoder();
    let firstController: ReadableStreamDefaultController<Uint8Array> | undefined;
    let chatCalls = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true, engine: "chatgpt", model: "gpt-5.6-sol" });
      if (url.includes("/agent/codex/sessions?")) return jsonResponse([]);
      if (url.endsWith("/agent/codex/chat") && init?.method === "POST") {
        chatCalls += 1;
        const sessionId = chatCalls === 1 ? "first-session" : "second-session";
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(encoder.encode(`data: ${JSON.stringify({ type: "session", session_id: sessionId })}\n\n`));
            if (chatCalls === 1) firstController = controller;
            else {
              controller.enqueue(encoder.encode(`data: ${JSON.stringify({ type: "text", delta: "Second finished" })}\n\n`));
              controller.close();
            }
          },
        });
        return { ok: true, body, json: async () => ({}) } as Response;
      }
      throw new Error(`Unexpected fetch: ${url}`);
    }));

    render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} open profiles={profiles} templates={templates} />);
    const textbox = await screen.findByPlaceholderText("Message Codex about Interviews Clips…");
    fireEvent.change(textbox, { target: { value: "First clip edit" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(chatCalls).toBe(1));

    fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
    expect(textbox).toBeEnabled();
    expect(textbox).toHaveValue("");
    fireEvent.change(textbox, { target: { value: "Second clip edit" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(chatCalls).toBe(2));

    const history = screen.getByRole("complementary", { name: "Conversation history" });
    fireEvent.click(within(history).getByRole("button", { name: /First clip edit/i }));
    expect(await screen.findByText("First clip edit", { selector: ".codex-user p" })).toBeInTheDocument();

    firstController?.close();
  });

  it("keeps a deliberately started new chat instead of snapping back to the last session", async () => {
    let detailLoads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true, engine: "chatgpt", model: "gpt-5.6-sol" });
      if (url.includes("/agent/codex/sessions?")) return jsonResponse([
        { id: "sess-existing", profile_id: "show-interviews", template_id: "template-interviews", title: "Yesterday's edit", model: "gpt-5.6-sol", updated_at: "2026-08-28T10:00:00Z" },
      ]);
      if (url.endsWith("/agent/codex/sessions/sess-existing")) {
        detailLoads += 1;
        return jsonResponse({
          id: "sess-existing", profile_id: "show-interviews", template_id: "template-interviews", title: "Yesterday's edit",
          model: "gpt-5.6-sol", updated_at: "2026-08-28T10:00:00Z",
          messages: [{ role: "user", content: [{ type: "text", text: "Yesterday's request" }] }],
        });
      }
      throw new Error(`Unexpected fetch: ${url}`);
    }));

    render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} open profiles={profiles} templates={templates} />);
    // The abandoned empty mount draft is replaced by the most recent session…
    expect(await screen.findByText("Yesterday's request", { selector: ".codex-user p" })).toBeInTheDocument();
    const loadsBeforeNewChat = detailLoads;

    // …but a chat the user starts on purpose must stay open and empty.
    fireEvent.click(screen.getByRole("button", { name: "New conversation" }));
    expect(await screen.findByText("Tell the AI what you added or want edited.")).toBeInTheDocument();
    await waitFor(() => expect(detailLoads).toBe(loadsBeforeNewChat));
    expect(screen.queryByText("Yesterday's request", { selector: ".codex-user p" })).not.toBeInTheDocument();
  });
});


it("keeps the Studio conversation and draft when it becomes the editor window, sending clip context separately", async () => {
  const requests: Record<string, unknown>[] = [];
  const session = { id: "studio-shared", profile_id: "show-interviews", template_id: "template-interviews", title: "My Studio edit", model: "gpt-5.6-sol", updated_at: "2026-09-10" };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true, editor_context_supported: true });
    if (url.includes("/agent/codex/sessions?")) return jsonResponse([session]);
    if (url.endsWith("/agent/codex/sessions/studio-shared")) return jsonResponse({ ...session, messages: [{ role: "assistant", content: [{ type: "text", text: "Earlier Studio reply" }] }] });
    if (url.endsWith("/agent/codex/chat")) { requests.push(JSON.parse(String(init?.body))); return new Response('data: {"type":"done"}\n\n'); }
    throw new Error(url);
  }));
  const context = { candidate_id: "clip-editor", expected_revision: 3, source_time: 20, clip_time: 5, selected_scene_ids: ["shot-2"] };
  const before = vi.fn(async () => context);
  const complete = vi.fn(async () => undefined);
  const props = { activeProfileId: "show-interviews", profiles, templates, onActivity: vi.fn(), open: true };
  const view = render(<CodexChatPanel {...props} inline />);
  await screen.findByText("Earlier Studio reply");
  fireEvent.change(screen.getByPlaceholderText("Message Codex about Interviews Clips…"), { target: { value: "Fix the selected scene" } });
  view.rerender(<CodexChatPanel {...props} inline={false} beforeSend={before} onTurnComplete={complete} editorClip={{ id: "clip-editor", title: "Open clip", profileId: "show-interviews", sourceTime: 20, clipTime: 5, selectedSceneCount: 1 }} />);
  expect(screen.getByText("Earlier Studio reply")).toBeInTheDocument();
  expect(screen.getByPlaceholderText("Message Codex about Interviews Clips…")).toHaveValue("Fix the selected scene");
  expect(screen.getByRole("dialog", { name: "Codex editor" })).not.toHaveAttribute("aria-modal");
  expect(screen.getByText("Linked clip: Open clip")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(complete).toHaveBeenCalledWith(context));
  expect(before).toHaveBeenCalledWith("show-interviews");
  expect(requests).toEqual([expect.objectContaining({ session_id: "studio-shared", message: "Fix the selected scene", editor_context: context })]);
  view.rerender(<CodexChatPanel {...props} inline />);
  expect(screen.getByText("Fix the selected scene")).toBeInTheDocument();
});

it("keeps the typed request and never sends if the editor cannot save first", async () => {
  const requests: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true, editor_context_supported: true });
    if (url.includes("/agent/codex/sessions?")) return jsonResponse([]);
    requests.push(url); throw new Error(url);
  }));
  const before = vi.fn(async () => { throw new Error("Save failed; your changes are still here."); });
  render(<CodexChatPanel activeProfileId="show-interviews" profiles={profiles} templates={templates} open inline onActivity={vi.fn()} beforeSend={before} />);
  const composer = await screen.findByPlaceholderText("Message Codex about Interviews Clips…");
  await waitFor(() => expect(composer).toBeEnabled());
  fireEvent.change(composer, { target: { value: "Keep my request" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("Save failed; your changes are still here.");
  expect(composer).toHaveValue("Keep my request");
  expect(requests).toEqual([]);
});


it("never sends clip edits to an older server that cannot attach editor context", async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true });
    if (url.includes("/agent/codex/sessions?")) return jsonResponse([]);
    throw new Error(url);
  });
  vi.stubGlobal("fetch", fetcher);
  const before = vi.fn();
  render(<CodexChatPanel activeProfileId="show-interviews" profiles={profiles} templates={templates} open onActivity={vi.fn()} beforeSend={before} editorClip={{ id: "clip", title: "My clip", profileId: "show-interviews", sourceTime: 0, clipTime: 0, selectedSceneCount: 0 }} />);
  const composer = await screen.findByPlaceholderText("Message Codex about Interviews Clips…");
  await waitFor(() => expect(composer).toBeEnabled());
  fireEvent.change(composer, { target: { value: "Fix this clip" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText(/No edit was sent/);
  expect(composer).toHaveValue("Fix this clip");
  expect(before).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.some(([url]) => String(url).endsWith("/chat"))).toBe(false);
});
it("offers a Stand-up Comedy Studio conversation before any clips exist", async () => {
  const standup = { id: "show-stand-up-comedy", name: "Stand-up Comedy", defaultTemplateId: "template-stand-up-comedy-stage-follow" };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true });
    if (url.includes("/agent/codex/sessions?")) return jsonResponse([]);
    throw new Error(url);
  }));
  const change = vi.fn();
  render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} onProfileChange={change} open profiles={[...profiles, standup]} templates={templates} />);
  fireEvent.click(await screen.findByRole("button", { name: "Start Stand-up Comedy chat" }));
  expect(change).toHaveBeenCalledWith(standup.id);
});

it.each([false,true])("does not unlock while framing is saving; completed review warning=%s is not an error", async warning => {
  const encoder=new TextEncoder();
  let stream!: ReadableStreamDefaultController<Uint8Array>;
  vi.stubGlobal("fetch",vi.fn(async(input: RequestInfo | URL)=> {
    const url=String(input);
    if(url.endsWith("/agent/codex/status")) return jsonResponse({configured:true});
    if(url.includes("/agent/codex/sessions?")) return jsonResponse([]);
    if(url.endsWith("/agent/codex/chat")) return new Response(new ReadableStream({start(controller){stream=controller;}}));
    throw new Error(url);
  }));
  const complete=vi.fn();
  render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} onTurnComplete={complete} open profiles={profiles} templates={templates} />);
  fireEvent.change(await screen.findByPlaceholderText("Message Codex about Interviews Clips…"),{target:{value:"Make one clip"}});
  fireEvent.click(screen.getByRole("button",{name:"Send"}));
  await waitFor(()=>expect(stream).toBeDefined());
  await act(async()=>{stream.enqueue(encoder.encode('data: {"type":"text","delta":"The moment is selected."}\n\ndata: {"type":"status","message":"Astra is still framing. Not finished yet."}\n\n'));});
  expect(await screen.findByRole("status")).toHaveTextContent("Astra is still framing");
  expect(screen.getByRole("button",{name:"Send"})).toBeDisabled();
  expect(complete).not.toHaveBeenCalled();
  await act(async()=>{stream.enqueue(encoder.encode(`data: ${JSON.stringify({type:"status",message:"Astra framing has finished saving.",...(warning ? {level:"warning"} : {})})}\n\ndata: {"type":"done"}\n\n`));stream.close();});
  await waitFor(()=>expect(complete).toHaveBeenCalledTimes(1));
  expect(screen.getByRole("status")).toHaveTextContent("has finished saving");
  expect(screen.getByRole("status").classList.contains("codex-review-warning")).toBe(warning);
  expect(document.querySelector(".codex-error")).toBeNull();
});

it("offers a Podcast Clips Studio conversation before any clips exist", async () => {
  const podcast = { id: "show-podcast-clips", name: "Podcast Clips", defaultTemplateId: "template-podcast-clips-split-track" };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/agent/codex/status")) return jsonResponse({ configured: true });
    if (url.includes("/agent/codex/sessions?")) return jsonResponse([]);
    throw new Error(url);
  }));
  const change = vi.fn();
  render(<CodexChatPanel activeProfileId="show-interviews" brandTemplateId="template-interviews" inline onActivity={vi.fn()} onProfileChange={change} open profiles={[...profiles, podcast]} templates={templates} />);
  fireEvent.click(await screen.findByRole("button", { name: "Start Podcast Clips chat" }));
  expect(change).toHaveBeenCalledWith(podcast.id);
});

describe("connection recovery", () => {
  it.each(["http", "network", "rpc", "malformed"])("does not request login for %s failures and recovers without losing the draft", async (failure) => {
    let healthy = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/agent/codex/status")) {
        if (healthy) return jsonResponse({configured:true, model:"gpt-6-astra", auth_state:"connected"});
        if (failure === "network") throw new TypeError("Failed to fetch");
        if (failure === "http") return new Response("Internal Server Error", {status:500});
        if (failure === "malformed") return jsonResponse({detail:"Busy"});
        return jsonResponse({configured:false, auth_state:"unavailable", hint:"Connection timeout"});
      }
      if (url.includes("/sessions?")) return jsonResponse([]);
      throw new Error(url);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<CodexChatPanel activeProfileId="show-interviews" inline open onActivity={vi.fn()} profiles={profiles} templates={templates}/>);
    await screen.findByText("Connection interrupted—not a sign-out");
    expect(screen.queryByRole("button",{name:"Open ChatGPT sign-in"})).toBeNull();
    const draft = screen.getByRole("textbox");
    expect(draft).toBeEnabled();
    fireEvent.change(draft,{target:{value:"Keep my draft"}});
    fireEvent.keyDown(draft,{key:"Enter"});
    expect(fetchMock.mock.calls.some(([url])=>String(url).endsWith("/chat"))).toBe(false);
    healthy = true;
    fireEvent(window,new Event("focus"));
    await waitFor(()=>expect(screen.queryByText("Connection interrupted—not a sign-out")).toBeNull());
    expect(draft).toHaveValue("Keep my draft");
    expect(screen.getByRole("button",{name:"Send"})).toBeEnabled();
  });

  it("offers login only for a confirmed signed-out account, even if Claude is available",async()=>{
    vi.stubGlobal("fetch",vi.fn(async(input:RequestInfo|URL)=>String(input).endsWith("/status")
      ? jsonResponse({configured:true,codex_configured:false,claude_configured:true,auth_state:"signed_out"}) : jsonResponse([])));
    render(<CodexChatPanel activeProfileId="show-interviews" inline open onActivity={vi.fn()} profiles={profiles} templates={templates}/>);
    expect(await screen.findByRole("button",{name:"Open ChatGPT sign-in"})).toBeEnabled();
    fireEvent.change(screen.getByRole("textbox"),{target:{value:"Draft while signed out"}});
    expect(screen.getByRole("button",{name:"Send"})).toBeDisabled();
  });

  it("retries interrupted checks automatically and stops polling after recovery",async()=>{
    vi.useFakeTimers();
    let checks=0;
    vi.stubGlobal("fetch",vi.fn(async(input:RequestInfo|URL)=>{
      if(String(input).endsWith("/status")) { checks++; return jsonResponse(checks===1 ? {configured:false,auth_state:"unavailable"} : {configured:true,auth_state:"connected"}); }
      return jsonResponse([]);
    }));
    const view=render(<CodexChatPanel activeProfileId="show-interviews" inline open onActivity={vi.fn()} profiles={profiles} templates={templates}/>);
    try {
      await act(async()=>{await vi.advanceTimersByTimeAsync(1);});
      expect(checks).toBe(1);
      await act(async()=>{await vi.advanceTimersByTimeAsync(15_000);});
      expect(checks).toBe(2);
      expect(screen.queryByText("Connection interrupted—not a sign-out")).toBeNull();
      await act(async()=>{await vi.advanceTimersByTimeAsync(60_000);});
      expect(checks).toBe(2);
    } finally {view.unmount();vi.useRealTimers();}
  });
});

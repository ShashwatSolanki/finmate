import { expect, it } from "vitest";
import { rememberConversation, replaceTurn, sidebarConversations, type ChatTurn } from "./chatTurns";

const first: ChatTurn = {
  title: "Food spending", phase: "pending", agent: "budget_planner",
  messages: [{ id: "q", role: "user", content: "Food spending", agent: null, created_at: "2026-12-01" }],
};
const second = { ...first, title: "My portfolio", agent: "investment_analyser" };

it("keeps concurrent prompts visible as replies arrive in reverse order", () => {
  const both = replaceTurn({ "local-a": first }, "local-b", second);
  const ready = replaceTurn(both, "local-b", { ...second, phase: "ready" }, "b");
  expect(ready["local-a"]).toBe(first);
  expect(ready["local-b"]).toBeUndefined();
  expect(ready.b.phase).toBe("ready");
  const saved = rememberConversation([], "b", ready.b);
  expect(sidebarConversations(saved, ready).map(chat => chat.id)).toEqual(["local-a", "b"]);
  const opened = replaceTurn(ready, "b");
  expect(sidebarConversations(saved, opened).map(chat => chat.id)).toEqual(["local-a", "b"]);
  expect(ready.b.phase).toBe("ready");
});

it("keeps a failed draft available while another conversation completes", () => {
  const failed = { ...first, phase: "failed" as const, draft: "food?", error: "Offline" };
  const turns = replaceTurn({ a: first, b: second }, "a", failed);
  expect(replaceTurn(turns, "b").a).toEqual(failed);
  expect(replaceTurn(turns, "a").b).toBe(second);
});

it("keeps a custom chat title and a single sidebar entry after refresh", () => {
  const saved = rememberConversation([], "a", { ...first, title: "Renamed" });
  const again = rememberConversation(saved, "a", first);
  expect(again).toHaveLength(1);
  expect(sidebarConversations(again, { a: first })[0].title).toBe("Renamed");
});

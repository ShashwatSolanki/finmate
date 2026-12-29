import type { ChatMessage, Conversation } from "./api";

export type ChatTurn = {
  title: string;
  messages: ChatMessage[];
  agent: string;
  phase: "pending" | "ready" | "failed";
  error?: string;
  draft?: string;
  jobId?: string;
  stage?: string;
  preview?: string;
};

export type ChatTurns = Record<string, ChatTurn>;

export function replaceTurn(turns: ChatTurns, id: string, turn?: ChatTurn, savedId = id): ChatTurns {
  const next = { ...turns };
  delete next[id];
  if (turn) next[savedId] = turn;
  return next;
}

export function sidebarConversations(conversations: Conversation[], turns: ChatTurns) {
  const titles = new Map(conversations.map(c => [c.id, c.title]));
  return [
    ...Object.entries(turns).map(([id, turn]) => ({
      id, phase: turn.phase, title: titles.get(id) ?? turn.title,
    })),
    ...conversations.filter(c => !turns[c.id]),
  ];
}

// Keep a new chat discoverable between the POST response and a list refresh,
// including when the refresh fails or a ready reply is opened immediately.
export function rememberConversation(conversations: Conversation[], id: string, turn: ChatTurn) {
  const existing = conversations.find(c => c.id === id);
  const last = turn.messages[turn.messages.length - 1];
  return [{
    id,
    title: existing?.title ?? turn.title,
    created_at: existing?.created_at ?? turn.messages[0].created_at,
    updated_at: last.created_at,
    message_count: turn.messages.length,
  }, ...conversations.filter(c => c.id !== id)];
}

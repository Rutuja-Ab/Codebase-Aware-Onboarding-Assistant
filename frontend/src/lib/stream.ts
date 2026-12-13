export interface ProvisionalCitationPayload {
  id: string | null;
  ordinal: number;
  label: string;
  source_type: string;
  file_path: string | null;
  start_line: number | null;
  end_line: number | null;
  commit_sha: string | null;
  issue_number: number | null;
  github_url: string | null;
}

export interface StreamErrorPayload {
  code: string;
  message: string;
  retryable: boolean;
  partial: boolean;
}

export type StreamEvent =
  | { type: "start"; data: { user_message_id: string; assistant_message_id: string } }
  | { type: "status"; data: { phase: "retrieving" | "generating" } }
  | { type: "sources"; data: { items: ProvisionalCitationPayload[] } }
  | { type: "token"; data: { text: string } }
  | {
      type: "done";
      data: {
        message_id: string;
        content: string;
        citations: ProvisionalCitationPayload[];
        partially_unsupported: boolean;
        status: string;
        usage: Record<string, unknown>;
      };
    }
  | { type: "error"; data: StreamErrorPayload };

function parseSseFrame(rawFrame: string): StreamEvent | null {
  const lines = rawFrame.split(/\r?\n/);
  let eventName = "";
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) {
      continue;
    }
    if (line.startsWith("event:")) {
      eventName = line.slice("event:".length).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice("data:".length).trimStart());
    }
  }

  if (!eventName || dataLines.length === 0) {
    return null;
  }

  const parsed = JSON.parse(dataLines.join("\n")) as unknown;
  switch (eventName) {
    case "start":
    case "status":
    case "sources":
    case "token":
    case "done":
    case "error":
      return { type: eventName, data: parsed } as StreamEvent;
    default:
      return null;
  }
}

/**
 * Incrementally parse a text/event-stream ReadableStream into typed StreamEvent objects.
 * Emits a synthetic terminal error event if the stream closes before `done` or `error`.
 */
export async function* readAnswerStream(
  body: ReadableStream<Uint8Array>,
  signal?: AbortSignal,
): AsyncGenerator<StreamEvent, void, void> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let sawTerminal = false;
  let sawToken = false;

  try {
    while (true) {
      if (signal?.aborted) {
        return;
      }
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        break;
      }
      buffer += decoder.decode(value, { stream: true });

      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        const parsed = parseSseFrame(frame);
        if (!parsed) {
          continue;
        }
        if (parsed.type === "token") {
          sawToken = true;
        } else if (parsed.type === "done" || parsed.type === "error") {
          sawTerminal = true;
        }
        yield parsed;
        if (sawTerminal) {
          return;
        }
      }
    }

    if (buffer.trim()) {
      const trailing = parseSseFrame(buffer);
      if (trailing) {
        if (trailing.type === "token") {
          sawToken = true;
        } else if (trailing.type === "done" || trailing.type === "error") {
          sawTerminal = true;
        }
        yield trailing;
      }
    }

    if (!sawTerminal && !signal?.aborted) {
      yield {
        type: "error",
        data: {
          code: "stream_truncated",
          message: "Answer stream ended unexpectedly before completion.",
          retryable: true,
          partial: sawToken,
        },
      };
    }
  } finally {
    reader.releaseLock();
  }
}

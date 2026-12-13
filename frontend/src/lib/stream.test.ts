import { describe, expect, it } from "vitest";
import { readAnswerStream, type StreamEvent } from "./stream";

function chunkedStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

describe("readAnswerStream", () => {
  it("parses events across split chunks and ignores keep-alive comments", async () => {
    const stream = chunkedStream([
      'event: start\ndata: {"user_message_id":"u1","assistant_message_id":"a1"}\n\n',
      ": keep-alive\n\nevent: status\n",
      'data: {"phase":"retrieving"}\n\nevent: token\ndata: {"text":"Hel"}\n\n',
      'event: token\ndata: {"text":"lo"}\n\nevent: done\ndata: {"message_id":"a1","content":"Hello","citations":[],"partially_unsupported":false,"status":"complete","usage":{}}\n\n',
    ]);

    const events: StreamEvent[] = [];
    for await (const ev of readAnswerStream(stream)) {
      events.push(ev);
    }

    expect(events.map((e) => e.type)).toEqual(["start", "status", "token", "token", "done"]);
    const doneEvent = events[4];
    expect(doneEvent?.type).toBe("done");
    if (doneEvent?.type === "done") {
      expect(doneEvent.data.content).toBe("Hello");
    }
  });

  it("emits a synthetic stream_truncated error when stream closes before done", async () => {
    const stream = chunkedStream([
      'event: start\ndata: {"user_message_id":"u1","assistant_message_id":"a1"}\n\n',
      'event: token\ndata: {"text":"Partial"}\n\n',
    ]);

    const events: StreamEvent[] = [];
    for await (const ev of readAnswerStream(stream)) {
      events.push(ev);
    }

    const last = events[events.length - 1];
    expect(last?.type).toBe("error");
    if (last?.type === "error") {
      expect(last.data.code).toBe("stream_truncated");
      expect(last.data.partial).toBe(true);
      expect(last.data.retryable).toBe(true);
    }
  });
});

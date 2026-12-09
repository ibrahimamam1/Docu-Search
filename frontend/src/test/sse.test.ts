import { describe, expect, it } from "vitest";
import { readSseStream, type SseFrame } from "../api/sse";

function makeChunkedStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

describe("readSseStream", () => {
  it("parses SSE frames split across arbitrary chunk boundaries", async () => {
    const stream = makeChunkedStream([
      ": keepalive\n\nevent: sour",
      'ces\ndata: {"session_id":"s1","citations":[]}\n\n',
      'event: token\ndata: {"delta":"Hello "}\n\n',
      'event: token\ndata: {"delta":"world"}\n\nevent: do',
      'ne\ndata: {"message_id":"m1"}\n\n',
    ]);

    const frames: SseFrame[] = [];
    await readSseStream(stream, (frame) => frames.push(frame));

    expect(frames).toEqual([
      { event: "sources", data: '{"session_id":"s1","citations":[]}' },
      { event: "token", data: '{"delta":"Hello "}' },
      { event: "token", data: '{"delta":"world"}' },
      { event: "done", data: '{"message_id":"m1"}' },
    ]);
  });

  it("stops reading cleanly when AbortController aborts", async () => {
    const controller = new AbortController();
    const stream = makeChunkedStream([
      'event: token\ndata: {"delta":"first"}\n\n',
      'event: token\ndata: {"delta":"second"}\n\n',
    ]);

    const frames: SseFrame[] = [];
    await readSseStream(
      stream,
      (frame) => {
        frames.push(frame);
        controller.abort();
      },
      controller.signal,
    );

    expect(frames).toHaveLength(1);
    expect(frames[0].data).toBe('{"delta":"first"}');
  });
});

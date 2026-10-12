import { afterEach, describe, expect, it } from "vitest";
import { createRequestId } from "./request-id";

const randomUUIDDescriptor = Object.getOwnPropertyDescriptor(
  crypto,
  "randomUUID",
);
const getRandomValuesDescriptor = Object.getOwnPropertyDescriptor(
  crypto,
  "getRandomValues",
);

afterEach(() => {
  for (const [key, descriptor] of [
    ["randomUUID", randomUUIDDescriptor],
    ["getRandomValues", getRandomValuesDescriptor],
  ] as const) {
    if (descriptor) Object.defineProperty(crypto, key, descriptor);
    else Reflect.deleteProperty(crypto, key);
  }
});

describe("finance submission request id", () => {
  it("uses the native UUID generator when available", () => {
    Object.defineProperty(crypto, "randomUUID", {
      value: () => "12345678-1234-4234-8234-123456789abc",
      configurable: true,
    });
    expect(createRequestId()).toBe("12345678-1234-4234-8234-123456789abc");
  });

  it("produces a standard version 4 UUID without randomUUID", () => {
    Object.defineProperty(crypto, "randomUUID", {
      value: undefined,
      configurable: true,
    });
    Object.defineProperty(crypto, "getRandomValues", {
      value: (bytes: Uint8Array) => {
        bytes.set([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]);
        return bytes;
      },
      configurable: true,
    });
    expect(createRequestId()).toBe("00010203-0405-4607-8809-0a0b0c0d0e0f");
  });
});

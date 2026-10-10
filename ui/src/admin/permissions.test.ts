import { describe, expect, it } from "vitest";
import { fuzzyScore } from "../app/workspace/QuickSwitcher";
import { formatKey, grantsOf, groupGrants, parseKey, slugify, viaLabel } from "./permissions";

describe("permission keys", () => {
  it("formats and parses resource keys", () => {
    const key = { organization: "moh", application: "smartai", resource: "lab-request", sub: "lab-result" };
    expect(formatKey(key)).toBe("moh:smartai:lab-request:lab-result");
    expect(parseKey("moh:smartai:lab-request:lab-result")).toEqual(key);
    expect(parseKey("moh:smartai:users")).toEqual({ organization: "moh", application: "smartai", resource: "users" });
    expect(parseKey("moh:smartai")).toBeNull();
    expect(parseKey("moh:smart ai:x")).toBeNull();
  });

  it("expands resources × actions", () => {
    expect(grantsOf(["moh:smartai:labs", "moh:smartai:pharmacy"], ["read", "Approve"])).toEqual([
      "moh:smartai:labs:read",
      "moh:smartai:labs:approve",
      "moh:smartai:pharmacy:read",
      "moh:smartai:pharmacy:approve",
    ]);
  });

  it("groups effective grants by resource with their sources", () => {
    const tree = groupGrants([
      { grant: "moh:smartai:labs:results:review", effect: "allow", permission: "a", via: ["group:ward-a"] },
      { grant: "moh:smartai:labs:results:review", effect: "allow", permission: "b", via: ["role:nurse"] },
      { grant: "moh:smartai:labs:read", effect: "allow", permission: "c", via: ["direct"] },
      { grant: "moh:smartai:labs:results:approve", effect: "deny", permission: "d", via: ["direct"] },
    ]);
    expect(tree.map((node) => [node.resource, node.sub])).toEqual([
      ["labs", undefined],
      ["labs", "results"],
    ]);
    expect(tree[1].actions).toEqual([
      { action: "review", effect: "allow", sources: ["group ward-a", "via role nurse"] },
      { action: "approve", effect: "deny", sources: ["assigned directly"] },
    ]);
    expect(viaLabel("role:nurse")).toBe("via role nurse");
  });

  it("makes Casdoor-safe names", () => {
    expect(slugify("Lab results (night shift)")).toBe("lab-results-night-shift");
    expect(slugify("Ünïcode Ward")).toBe("unicode-ward");
  });
});

describe("quick switcher matching", () => {
  it("prefers substrings, then letters in order", () => {
    expect(fuzzyScore("Lab request", "lab")).toBe(0);
    expect(fuzzyScore("Lab request", "req")).toBe(4);
    expect(fuzzyScore("Lab request", "lbrq")).toBeGreaterThan(100);
    expect(fuzzyScore("Lab request", "xyz")).toBe(-1);
  });
});

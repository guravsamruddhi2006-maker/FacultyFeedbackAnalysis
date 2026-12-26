import { describe, expect, it } from "vitest";

import { sentimentDisplayLabel } from "@/lib/sentiment";

describe("sentimentDisplayLabel", () => {
  it("keeps positive and neutral labels unchanged", () => {
    expect(sentimentDisplayLabel("positive")).toBe("Positive");
    expect(sentimentDisplayLabel("neutral")).toBe("Neutral");
  });

  it("renames the negative category to Needs Improvement", () => {
    expect(sentimentDisplayLabel("negative")).toBe("Needs Improvement");
  });

  it("passes unknown labels through unchanged", () => {
    expect(sentimentDisplayLabel("mixed")).toBe("mixed");
  });
});

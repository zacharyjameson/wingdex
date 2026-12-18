import { describe, it, expect } from "vitest";
import { percentileBarStep } from "../src/lib/format/percentileTier.js";

// percentileBarStep rounds a percentile to the nearest 5 so a bar's fill
// width can be one of 21 precomputed, same-origin CSS classes
// (.pbar-w-0 .. .pbar-w-100 in global.css) instead of a dynamic inline
// style="width: X%" attribute -- this site's CSP is style-src 'self'
// with no 'unsafe-inline', which would silently drop that attribute in
// a browser actually enforcing the policy. See StatRow.astro and
// StyleBars.astro, both consumers.
describe("percentileBarStep", () => {
  it("rounds to the nearest 5", () => {
    expect(percentileBarStep(83.3)).toBe(85);
    expect(percentileBarStep(82)).toBe(80);
    expect(percentileBarStep(87.5)).toBe(90);
  });

  it("is exact at multiples of 5", () => {
    expect(percentileBarStep(0)).toBe(0);
    expect(percentileBarStep(50)).toBe(50);
    expect(percentileBarStep(100)).toBe(100);
  });

  it("clamps out-of-range input instead of producing an unknown class", () => {
    expect(percentileBarStep(-5)).toBe(0);
    expect(percentileBarStep(104)).toBe(100);
  });
});

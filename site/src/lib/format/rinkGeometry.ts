// Real-rink-graphic task (2026-12-23): the fixed, real-feet geometry
// for the offensive-zone half-rink diagram, shared by every shot-chart
// component (skater page: his own shots; goalie page: shots he
// faced -- same drawing, same coordinate convention, see
// ShotDotRink.astro's module comment for why no per-role flip is
// needed). Independent of any league's zone-map config -- these are
// real NHL-spec rink dimensions (in feet), never derived from
// config/leagues.json, and apply identically to both leagues (PWHL
// plays on the same size regulation rink; its own shots are converted
// to these exact feet by sources/pwhl.py's _units_to_feet before this
// geometry ever sees them).
//
// Drawn in NORMAL (unrotated) real-feet coordinates -- x = depth from
// center ice toward the net (25ft at the blue line, 100ft at the end
// boards), y = side-to-side (-42.5 to 42.5ft) -- then rotated -90deg as
// a single <g transform> in the component, which is what actually puts
// the net at the TOP of the rendered image. Every shot's already-
// normalized (x_norm, y_norm) plots directly in this same coordinate
// system with no further transform.
export const BLUE_LINE_X = 25;
export const GOAL_LINE_X = 89;
export const BOARDS_X = 100;
export const RINK_HALF_WIDTH = 42.5;
export const CORNER_RADIUS = 28;

export const CREASE_RADIUS = 6;

// Net and trapezoid are schematic (visually suggestive), not drafted
// to exact NHL spec -- same convention as this site's other shot-chart
// decorations (see the pre-existing net rect this replaces).
export const NET_HALF_WIDTH = 3; // 6ft wide, centered on y=0
export const NET_DEPTH = 3.5;
export const TRAPEZOID_HALF_WIDTH_AT_GOAL_LINE = 11; // 22ft wide
export const TRAPEZOID_HALF_WIDTH_AT_BOARDS = 14; // 28ft wide

export const FACEOFF_CIRCLE_RADIUS = 15;
export const FACEOFF_CIRCLE_X = 69;
export const FACEOFF_CIRCLE_Y = 22;
export const FACEOFF_DOT_RADIUS = 1;
export const NEUTRAL_FACEOFF_DOT_X = 20; // 5ft back of the blue line, real spec
export const NEUTRAL_FACEOFF_DOT_Y = 22;
export const HASH_MARK_LENGTH = 2;

// A little real-feet padding beyond the blue line (to fit the neutral-
// zone faceoff dots, which sit outside the drawn offensive zone itself)
// and beyond the boards (so a 0.5-unit stroke never gets clipped).
const PAD_LOW_X = 7;
const PAD_HIGH_X = 2;
const PAD_Y = 2;

export interface RinkViewBox {
  minX: number;
  minY: number;
  width: number;
  height: number;
}

/** The outer SVG viewBox, in already-ROTATED (screen) coordinates --
 * real feet (x, y) maps to screen (y, -x) under the component's
 * `rotate(-90)` group transform, which is what actually puts the net
 * at the top (x=100, the highest real-feet x, becomes the smallest/
 * topmost screen y). Computed once here so every chart component uses
 * the identical frame. */
export function rinkViewBox(): RinkViewBox {
  const xMin = BLUE_LINE_X - PAD_LOW_X;
  const xMax = BOARDS_X + PAD_HIGH_X;
  const yMin = -RINK_HALF_WIDTH - PAD_Y;
  const yMax = RINK_HALF_WIDTH + PAD_Y;
  // screen_x spans [yMin, yMax]; screen_y spans [-xMax, -xMin].
  return { minX: yMin, minY: -xMax, width: yMax - yMin, height: xMax - xMin };
}

/** The rink-surface outline: a straight cut at the blue line, straight
 * side boards, and a real 28ft-radius rounded corner at each end-boards
 * corner -- never a plain rectangle (the "soccer pitch" this task
 * replaces). */
export function rinkSurfacePath(): string {
  const yTop = RINK_HALF_WIDTH;
  const yBottom = -RINK_HALF_WIDTH;
  const cornerStartX = BOARDS_X - CORNER_RADIUS;
  const cornerEdgeY = RINK_HALF_WIDTH - CORNER_RADIUS;
  return [
    `M ${BLUE_LINE_X},${yBottom}`,
    `L ${cornerStartX},${yBottom}`,
    `A ${CORNER_RADIUS},${CORNER_RADIUS} 0 0 1 ${BOARDS_X},${-cornerEdgeY}`,
    `L ${BOARDS_X},${cornerEdgeY}`,
    `A ${CORNER_RADIUS},${CORNER_RADIUS} 0 0 1 ${cornerStartX},${yTop}`,
    `L ${BLUE_LINE_X},${yTop}`,
    "Z",
  ].join(" ");
}

/** The trapezoid behind the net (goal line to end boards), 22ft wide
 * at the goal line, 28ft wide at the boards -- NHL spec. */
export function trapezoidPath(): string {
  return [
    `M ${GOAL_LINE_X},${-TRAPEZOID_HALF_WIDTH_AT_GOAL_LINE}`,
    `L ${GOAL_LINE_X},${TRAPEZOID_HALF_WIDTH_AT_GOAL_LINE}`,
    `L ${BOARDS_X},${TRAPEZOID_HALF_WIDTH_AT_BOARDS}`,
    `L ${BOARDS_X},${-TRAPEZOID_HALF_WIDTH_AT_BOARDS}`,
    "Z",
  ].join(" ");
}

/** The goal crease: a real semicircle, flat side on the goal line,
 * bulging toward the slot (x < goal line). */
export function creasePath(): string {
  return [
    `M ${GOAL_LINE_X},${-CREASE_RADIUS}`,
    `A ${CREASE_RADIUS},${CREASE_RADIUS} 0 0 0 ${GOAL_LINE_X},${CREASE_RADIUS}`,
  ].join(" ");
}

export interface HashMark {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

/** Four short, schematic tick marks just outside a faceoff circle
 * (real hash marks are a precise, fiddly spec -- this is visually
 * suggestive, not drafted to exact dimensions, same convention as the
 * net/trapezoid above). `circleY` is the circle's own center (+22 or
 * -22) so this works for both faceoff circles. */
export function hashMarksFor(circleY: number): HashMark[] {
  const r = FACEOFF_CIRCLE_RADIUS;
  const marks: HashMark[] = [];
  for (const dx of [-2, 2]) {
    for (const dy of [-2, 2]) {
      const x = FACEOFF_CIRCLE_X + dx;
      const y = circleY + r * Math.sign(dy) + dy;
      marks.push({ x1: x, y1: y, x2: x, y2: y + Math.sign(dy) * HASH_MARK_LENGTH });
    }
  }
  return marks;
}

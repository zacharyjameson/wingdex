// Mirrors data/schema/lines.schema.json.
export interface ForwardLine {
  line: number;
  lw: number | null;
  c: number | null;
  rw: number | null;
}

export interface DefensePair {
  pair: number;
  ld: number | null;
  rd: number | null;
}

export interface LinesDoc {
  as_of: string;
  forward_lines: ForwardLine[];
  defense_pairs: DefensePair[];
  goalies: { starter: number | null; backup: number | null };
}

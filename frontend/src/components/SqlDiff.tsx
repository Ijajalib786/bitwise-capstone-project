type Line = { kind: "same" | "add" | "del"; text: string };

/** A line diff (longest common subsequence). Scripts are short; very long ones are not compared. */
export function diffLines(before: string, after: string): Line[] | null {
  const a = before.split("\n");
  const b = after.split("\n");
  if (a.length * b.length > 4_000_000) return null;
  const table = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      table[i][j] = a[i] === b[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
    }
  }
  const out: Line[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      out.push({ kind: "same", text: a[i] });
      i++;
      j++;
    } else if (table[i + 1][j] >= table[i][j + 1]) {
      out.push({ kind: "del", text: a[i++] });
    } else {
      out.push({ kind: "add", text: b[j++] });
    }
  }
  while (i < a.length) out.push({ kind: "del", text: a[i++] });
  while (j < b.length) out.push({ kind: "add", text: b[j++] });
  return out;
}

const STYLE = {
  same: "text-slate-300",
  add: "bg-green-900/60 text-green-100",
  del: "bg-red-900/60 text-red-100",
};
const MARK = { same: "  ", add: "+ ", del: "- " };

export default function SqlDiff({ before, after }: { before: string; after: string }) {
  const lines = diffLines(before, after);
  if (!lines) return <p className="text-sm text-slate-600">The scripts are too long to compare here.</p>;
  const changed = lines.filter((l) => l.kind !== "same").length;
  if (changed === 0) return <p className="text-sm text-slate-600">The script did not change.</p>;
  return (
    <div className="space-y-1">
      <p className="text-xs text-slate-600">{changed} changed line(s). Red was removed, green was added.</p>
      <pre className="max-h-80 overflow-auto rounded-md bg-slate-900 p-2 font-mono text-xs">
        {lines.map((line, i) => (
          <div key={i} className={STYLE[line.kind]}>
            {MARK[line.kind]}
            {line.text}
          </div>
        ))}
      </pre>
    </div>
  );
}

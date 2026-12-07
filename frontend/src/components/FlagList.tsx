const INJECTION = "Possible instructions aimed at an AI";

export default function FlagList({ flags }: { flags: string[] }) {
  if (flags.length === 0) {
    return <p className="text-sm text-green-800">✓ No flags: every value met the confidence threshold and checks.</p>;
  }
  return (
    <ul className="space-y-1.5">
      {flags.map((flag, i) => {
        const injection = flag.startsWith(INJECTION);
        return (
          <li
            key={i}
            className={`flex gap-2 rounded-md border px-2.5 py-1.5 text-sm ${
              injection ? "border-red-300 bg-red-50 text-red-900" : "border-amber-300 bg-amber-50 text-amber-900"
            }`}
          >
            <span aria-hidden="true">{injection ? "⚠" : "▲"}</span>
            <span>
              {injection && <b>Warning: </b>}
              {flag}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

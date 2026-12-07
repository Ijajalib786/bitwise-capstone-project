import type { Extraction, FieldValue, Template } from "../api/types";

export const editKey = (record: number | null, field: string) => `${record ?? "s"}:${field}`;

const SOURCE_IMAGE = /^image:(\d+)$/;

function Cell({
  field,
  name,
  record,
  value,
  edited,
  editable,
  threshold,
  onEdit,
  onOpenImage,
}: {
  field: FieldValue | undefined;
  name: string;
  record: number | null;
  value: string;
  edited: boolean;
  editable: boolean;
  threshold: number;
  onEdit: (record: number | null, field: string, value: string) => void;
  onOpenImage: (n: number) => void;
}) {
  const low = !!field && field.confidence < threshold;
  const flagged = !!field && (field.flagged || low);
  const image = field ? SOURCE_IMAGE.exec(field.source) : null;
  const label = `${record === null ? "Shared" : `Row ${record + 1}`} ${name}`;
  return (
    <div className="space-y-0.5">
      <input
        aria-label={label}
        value={value}
        readOnly={!editable}
        onChange={(e) => onEdit(record, name, e.target.value)}
        className={`w-full min-w-[7rem] rounded border px-1.5 py-1 font-mono text-xs tabular-nums ${
          edited
            ? "border-blue-500 bg-blue-50"
            : flagged
              ? "border-amber-400 bg-amber-50"
              : "border-slate-300 bg-white"
        } ${editable ? "" : "cursor-default"}`}
      />
      {field && (
        <div className="flex items-center gap-1.5 text-[11px] text-slate-600">
          <span className={`tabular-nums ${flagged ? "font-semibold text-amber-800" : ""}`}>
            {flagged ? "▲ " : ""}
            {field.confidence.toFixed(2)}
          </span>
          <span aria-hidden="true">·</span>
          {image ? (
            <button type="button" className="text-blue-700 underline" onClick={() => onOpenImage(Number(image[1]))}>
              {field.source}
            </button>
          ) : (
            <span>{field.source}</span>
          )}
        </div>
      )}
      {field?.note && <p className="text-[11px] text-amber-800">{field.note}</p>}
    </div>
  );
}

export default function FieldTable({
  extraction,
  template,
  pending,
  editable,
  threshold,
  onEdit,
  onOpenImage,
}: {
  extraction: Extraction;
  template: Template | undefined;
  pending: Record<string, string>;
  editable: boolean;
  threshold: number;
  onEdit: (record: number | null, field: string, value: string) => void;
  onOpenImage: (n: number) => void;
}) {
  const sharedNames = Array.from(
    new Set([...(template?.shared_fields.map((f) => f.name) ?? []), ...Object.keys(extraction.shared)]),
  );
  const recordNames = Array.from(
    new Set([
      ...(template?.record_fields.map((f) => f.name) ?? []),
      ...extraction.records.flatMap((r) => Object.keys(r)),
    ]),
  );
  const roleOf = (name: string) =>
    [...(template?.record_fields ?? []), ...(template?.shared_fields ?? [])].find((f) => f.name === name)?.role;
  const shown = (record: number | null, name: string, field: FieldValue | undefined) => {
    const key = editKey(record, name);
    return key in pending ? pending[key] : field?.value == null ? "" : String(field.value);
  };

  return (
    <div className="space-y-4">
      {sharedNames.length > 0 && (
        <div>
          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
            Shared (applies to every row)
          </h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {sharedNames.map((name) => (
              <div key={name}>
                <p className="mb-0.5 text-xs font-medium text-slate-700">{name}</p>
                <Cell
                  field={extraction.shared[name]}
                  name={name}
                  record={null}
                  value={shown(null, name, extraction.shared[name])}
                  edited={editKey(null, name) in pending}
                  editable={editable}
                  threshold={threshold}
                  onEdit={onEdit}
                  onOpenImage={onOpenImage}
                />
              </div>
            ))}
          </div>
        </div>
      )}
      <div>
        <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
          Rows to change ({extraction.records.length})
        </h3>
        {extraction.records.length === 0 ? (
          <p className="text-sm text-slate-600">No rows were found.</p>
        ) : (
          <div className="overflow-auto">
            <table className="w-full border-collapse text-left">
              <thead>
                <tr>
                  <th className="sticky top-0 border-b border-slate-200 bg-slate-50 px-2 py-1 text-xs font-medium text-slate-600">
                    #
                  </th>
                  {recordNames.map((name) => (
                    <th
                      key={name}
                      className="sticky top-0 border-b border-slate-200 bg-slate-50 px-2 py-1 text-xs font-medium text-slate-600"
                    >
                      {name}
                      {roleOf(name) && <span className="ml-1 font-normal text-slate-400">({roleOf(name)})</span>}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {extraction.records.map((record, index) => (
                  <tr key={index} className="align-top">
                    <td className="border-b border-slate-100 px-2 py-1.5 text-xs tabular-nums text-slate-500">
                      {index + 1}
                    </td>
                    {recordNames.map((name) => (
                      <td key={name} className="border-b border-slate-100 px-2 py-1.5">
                        <Cell
                          field={record[name]}
                          name={name}
                          record={index}
                          value={shown(index, name, record[name])}
                          edited={editKey(index, name) in pending}
                          editable={editable}
                          threshold={threshold}
                          onEdit={onEdit}
                          onOpenImage={onOpenImage}
                        />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

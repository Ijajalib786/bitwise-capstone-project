import { imageUrl } from "../api/client";
import type { ImageInfo } from "../api/types";

export default function ImageViewer({
  runId,
  images,
  selected,
  onSelect,
}: {
  runId: string;
  images: ImageInfo[];
  selected: number | null;
  onSelect: (n: number | null) => void;
}) {
  if (images.length === 0) return <p className="text-sm text-slate-500">This email has no images.</p>;
  const current = images.find((i) => i.index === selected) ?? null;
  return (
    <div className="space-y-2">
      <ul className="flex flex-wrap gap-2">
        {images.map((image) => (
          <li key={image.index}>
            <button
              type="button"
              onClick={() => onSelect(selected === image.index ? null : image.index)}
              aria-pressed={selected === image.index}
              className={`block rounded-md border p-1 text-left ${
                selected === image.index ? "border-blue-600 ring-2 ring-blue-200" : "border-slate-300"
              }`}
            >
              <img
                src={imageUrl(runId, image.index)}
                alt={`Image ${image.index}${image.name ? ` (${image.name})` : ""}`}
                className="h-20 w-28 object-cover"
                loading="lazy"
              />
              <span className="block text-xs text-slate-600">
                image:{image.index} · {image.width}×{image.height}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {current && (
        <div className="rounded-md border border-slate-300 bg-slate-50 p-2">
          <div className="mb-1 flex items-center justify-between text-xs text-slate-600">
            <span>image:{current.index}</span>
            <button type="button" className="text-blue-700 underline" onClick={() => onSelect(null)}>
              Close
            </button>
          </div>
          <img src={imageUrl(runId, current.index)} alt={`Image ${current.index} enlarged`} className="max-h-[28rem] w-full object-contain" />
        </div>
      )}
    </div>
  );
}

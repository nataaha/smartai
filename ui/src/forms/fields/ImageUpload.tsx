import { useRef, useState, type DragEvent } from "react";
import { useController } from "react-hook-form";
import { buttonClass, type FieldComponentProps } from "../context";
import { useFileUrl, useUploadFiles } from "../queries";
import type { FileRef } from "../types";

const isFileRef = (value: unknown): value is FileRef =>
  typeof value === "object" && value !== null && typeof (value as FileRef).id === "string";

/** The file references held by an image field: one object, or a list of them. */
export function fileRefs(value: unknown): FileRef[] {
  return (Array.isArray(value) ? value : [value]).filter(isFileRef);
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

const isImage = (file: FileRef) => !file.contentType || file.contentType.startsWith("image/");

function Thumbnail({ file, onRemove }: { file: FileRef; onRemove?: () => void }) {
  const { url, isError } = useFileUrl(file.id);
  const image = isImage(file);
  return (
    <li className="group relative overflow-hidden rounded-md border border-slate-200 bg-slate-50">
      {url ? (
        <a href={url} target="_blank" rel="noreferrer" title={`Open ${file.filename}`}>
          {image ? (
            <img src={url} alt={file.filename} className="aspect-square w-full object-cover" />
          ) : (
            <span className="flex aspect-square w-full flex-col items-center justify-center gap-1 text-slate-600">
              <span className="rounded bg-red-600 px-2 py-0.5 text-xs font-semibold text-white">
                {file.contentType === "application/pdf" ? "PDF" : "FILE"}
              </span>
              <span className="text-xs underline">Open</span>
            </span>
          )}
        </a>
      ) : (
        <div className="flex aspect-square w-full items-center justify-center p-2 text-center text-xs text-slate-500">
          {isError ? `Could not load the ${image ? "image" : "file"}` : "Loading…"}
        </div>
      )}
      <div className="truncate px-2 py-1 text-xs text-slate-600" title={file.filename}>
        {file.filename} · {formatSize(file.size)}
      </div>
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove ${file.filename}`}
          className="absolute right-1 top-1 rounded-full bg-white/90 px-2 py-0.5 text-sm font-semibold text-slate-700 shadow hover:bg-red-600 hover:text-white"
        >
          ×
        </button>
      )}
    </li>
  );
}

/** Uploaded files as thumbnails — images as pictures, documents as tiles (each fetched with the user's token). */
export function ImageGallery({ files, onRemove }: { files: FileRef[]; onRemove?: (file: FileRef) => void }) {
  if (!files.length) return null;
  return (
    <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
      {files.map((file) => (
        <Thumbnail key={file.id} file={file} onRemove={onRemove && (() => onRemove(file))} />
      ))}
    </ul>
  );
}

/** Whether `file` is one of the types an `accept` list (`image/*,application/pdf`) allows. */
export function accepts(accept: string, file: { type: string; name: string }): boolean {
  return accept.split(",").some((entry) => {
    const pattern = entry.trim().toLowerCase();
    if (!pattern) return false;
    if (pattern.startsWith(".")) return file.name.toLowerCase().endsWith(pattern);
    if (pattern.endsWith("/*")) return file.type.startsWith(pattern.slice(0, -1));
    return file.type === pattern;
  });
}

const IMAGES = "image/*";
const IMAGES_AND_PDF = "image/*,application/pdf";

/**
 * One image or several (`image`), or one document or several (`file`: images and
 * PDFs). `props`: `multiple`, `accept` (default `image/*`; `file`:
 * `image/*,application/pdf`), `maxFiles`, `maxSizeMb`. The value is a `FileRef`
 * or, when multiple, a list of them.
 */
export function ImageUploadField({ field: definition, name, schema, id, readOnly, invalid, label }: FieldComponentProps) {
  const { field } = useController({ name });
  const upload = useUploadFiles();
  const input = useRef<HTMLInputElement>(null);
  const [problem, setProblem] = useState<string>();
  const [dragging, setDragging] = useState(false);

  const props = definition.props ?? {};
  const multiple = props.multiple === true || schema.type === "array";
  const documents = definition.component === "file";
  const accept = typeof props.accept === "string" ? props.accept : documents ? IMAGES_AND_PDF : IMAGES;
  const noun = documents ? "file" : "image";
  const maxFiles = multiple ? Number(props.maxFiles ?? schema.maxItems ?? Infinity) : 1;
  const maxBytes = typeof props.maxSizeMb === "number" ? props.maxSizeMb * 1024 * 1024 : Infinity;

  const files = fileRefs(field.value);
  const full = multiple && files.length >= maxFiles;

  function setFiles(next: FileRef[]) {
    field.onChange(multiple ? (next.length ? next : undefined) : next[0]);
  }

  async function add(selected: File[]) {
    setProblem(undefined);
    if (!selected.length) return;
    const refused = selected.find((file) => !accepts(accept, file));
    if (refused) return setProblem(documents ? `${refused.name} is not a file type this field accepts.` : `${refused.name} is not an image.`);
    const tooBig = selected.find((file) => file.size > maxBytes);
    if (tooBig) return setProblem(`${tooBig.name} is larger than ${props.maxSizeMb} MB.`);
    // A single-image field replaces its picture; a multiple one appends up to the limit.
    const room = multiple ? maxFiles - files.length : 1;
    if (selected.length > room) {
      return setProblem(multiple ? `You can add ${room} more ${noun}${room === 1 ? "" : "s"} (at most ${maxFiles}).` : `Choose one ${noun}.`);
    }
    try {
      const uploaded = await upload.mutateAsync(selected);
      setFiles(multiple ? [...files, ...uploaded] : uploaded);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "The upload failed.");
    } finally {
      field.onBlur();
    }
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    if (!readOnly && !upload.isPending) void add([...event.dataTransfer.files]);
  }

  return (
    <div className="space-y-3">
      {!readOnly && !full && (
        <div
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          data-dragging={dragging}
          aria-invalid={invalid}
          className="flex flex-col items-center gap-2 rounded-md border-2 border-dashed border-slate-300 bg-slate-50 px-4 py-5 text-center text-sm text-slate-600 data-[dragging=true]:border-indigo-500 data-[dragging=true]:bg-indigo-50 aria-[invalid=true]:border-red-400"
        >
          <input
            ref={(element) => {
              input.current = element;
              field.ref(element);
            }}
            id={id}
            type="file"
            className="sr-only"
            accept={accept}
            multiple={multiple}
            aria-label={label}
            onChange={(event) => {
              void add([...(event.target.files ?? [])]);
              event.target.value = ""; // so the same file can be chosen again
            }}
          />
          <button type="button" className={buttonClass} disabled={upload.isPending} onClick={() => input.current?.click()}>
            {upload.isPending ? "Uploading…" : files.length && !multiple ? `Replace ${noun}` : multiple ? `Choose ${noun}s` : `Choose ${noun}`}
          </button>
          <span>
            or drop {multiple ? `${noun}s` : `a${documents ? "" : "n"} ${noun}`} here
            {Number.isFinite(maxFiles) && multiple ? ` · up to ${maxFiles}` : ""}
            {Number.isFinite(maxBytes) ? ` · max ${props.maxSizeMb} MB each` : ""}
          </span>
        </div>
      )}
      {problem && (
        <p role="alert" className="text-sm text-red-600">
          {problem}
        </p>
      )}
      <ImageGallery
        files={files}
        onRemove={readOnly ? undefined : (file) => setFiles(files.filter((item) => item.id !== file.id))}
      />
      {readOnly && !files.length && <p className="text-sm text-slate-400">No {noun}</p>}
    </div>
  );
}

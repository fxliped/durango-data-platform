import { useQueryClient } from "@tanstack/react-query";
import { Upload } from "lucide-react";
import { useRef, useState, type DragEvent } from "react";

import { uploadFile } from "../api/upload";

// Keep in sync with src/durango/upload/formats.py (the API rejects anything else).
// ".gz" too: some browsers' file pickers only match the last suffix of ".csv.gz".
const ACCEPT = [
  ".csv", ".tsv", ".csv.gz", ".tsv.gz", ".gz", ".xlsx", ".json", ".ndjson", ".jsonl", ".parquet",
  ".png", ".jpg", ".jpeg", ".webp",
].join(",");
const MAX_BYTES = 250 * 1024 * 1024;

interface Job {
  name: string;
  percent: number;
  error?: string;
}

/** Drag files in (or click). Each file goes straight to S3 with a progress bar. */
export function Dropzone({ workspaceId }: { workspaceId?: number }) {
  const queryClient = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [jobs, setJobs] = useState<Job[]>([]);

  const update = (name: string, patch: Partial<Job>) =>
    setJobs((all) => all.map((j) => (j.name === name ? { ...j, ...patch } : j)));

  async function start(files: FileList | null) {
    if (!files) return;
    for (const file of Array.from(files)) {
      if (file.size > MAX_BYTES) {
        setJobs((all) => [...all, { name: file.name, percent: 0, error: "Larger than 250 MB" }]);
        continue;
      }
      setJobs((all) => [...all, { name: file.name, percent: 0 }]);
      try {
        await uploadFile(file, workspaceId, (percent) => update(file.name, { percent }));
        setJobs((all) => all.filter((j) => j.name !== file.name)); // done: the table takes over
      } catch (err) {
        update(file.name, { error: err instanceof Error ? err.message : "Upload failed" });
      }
      await queryClient.invalidateQueries({ queryKey: ["uploads"] });
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    void start(e.dataTransfer.files);
  }

  return (
    <section>
      <div
        className={`dropzone${dragging ? " dragging" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => input.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
      >
        <Upload size={20} strokeWidth={1.75} />
        <div>
          <p className="dropzone-title">Drop files to upload, or click to browse</p>
          <p className="muted small">CSV, TSV, Excel, JSON, Parquet (or .csv.gz), PNG, JPG, WEBP · up to 250 MB</p>
        </div>
        <input
          ref={input}
          type="file"
          accept={ACCEPT}
          multiple
          hidden
          onChange={(e) => {
            void start(e.target.files);
            e.target.value = ""; // allow picking the same file again
          }}
        />
      </div>

      {jobs.map((job) => (
        <div key={job.name} className="job">
          <span className="job-name">{job.name}</span>
          {job.error ? (
            <span className="error-text">{job.error}</span>
          ) : (
            <div className="progress" aria-label={`${job.percent}%`}>
              <div style={{ width: `${job.percent}%` }} />
            </div>
          )}
        </div>
      ))}
    </section>
  );
}

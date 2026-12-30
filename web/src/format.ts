export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

export const formatDate = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

export const formatNumber = (n: number) => n.toLocaleString();

// Double suffixes first: the last one alone (".gz") doesn't say what's inside
const KINDS: [suffix: string, label: string][] = [
  [".csv.gz", "CSV (gzip)"],
  [".tsv.gz", "TSV (gzip)"],
  [".xlsx", "Excel"],
  [".ndjson", "NDJSON"],
  [".jsonl", "NDJSON"],
  [".parquet", "Parquet"],
];

/** cities.csv -> CSV, cities.csv.gz -> CSV (gzip), report.xlsx -> Excel */
export function fileKind(contentType: string, filename: string): string {
  const name = filename.toLowerCase();
  const known = KINDS.find(([suffix]) => name.endsWith(suffix));
  if (known) return known[1];
  return filename.includes(".") ? filename.split(".").pop()!.toUpperCase() : contentType;
}

import type { UploadStatus } from "../api/client";

const LABELS: Record<UploadStatus, string> = {
  pending: "Uploading",
  uploaded: "Uploaded",
  processing: "Processing",
  ready: "Ready",
  failed: "Failed",
  needs_review: "Needs review",
};

export function StatusBadge({ status }: { status: UploadStatus }) {
  return <span className={`badge badge-${status}`}>{LABELS[status]}</span>;
}

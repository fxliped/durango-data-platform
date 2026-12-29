import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { api, isInFlight } from "../api/client";
import { fileKind, formatBytes, formatDate, formatNumber } from "../format";
import { StatusBadge } from "./StatusBadge";

/** Uploads as a table: yours, or one workspace's. Polls while any are processing. */
export function DatasetTable({ workspaceId, limit }: { workspaceId?: number; limit?: number }) {
  const uploads = useQuery({
    queryKey: ["uploads", { workspaceId }],
    queryFn: () => api.listUploads(workspaceId),
    refetchInterval: (query) => (query.state.data?.some((u) => isInFlight(u.status)) ? 1500 : false),
  });

  if (uploads.isPending) return <p className="muted">Loading…</p>;
  if (uploads.isError) return <p className="error-text">{uploads.error.message}</p>;
  if (uploads.data.length === 0) {
    return <p className="empty">No datasets yet. Uploads will appear here.</p>;
  }

  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>Name</th>
            <th>Type</th>
            <th className="num">Rows</th>
            <th className="num">Size</th>
            <th>Status</th>
            <th>Uploaded</th>
          </tr>
        </thead>
        <tbody>
          {uploads.data.slice(0, limit).map((u) => (
            <tr key={u.id}>
              <td>
                <Link to={`/datasets/${u.id}`}>{u.title}</Link>
              </td>
              <td className="muted">{fileKind(u.content_type, u.original_filename)}</td>
              <td className="num">{u.row_count === null ? "—" : formatNumber(u.row_count)}</td>
              <td className="num">{formatBytes(u.size_bytes)}</td>
              <td>
                <StatusBadge status={u.status} />
              </td>
              <td className="muted">{formatDate(u.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";

import { api } from "../api/client";
import { DatasetTable } from "../components/DatasetTable";
import { Dropzone } from "../components/Dropzone";

export function WorkspacePage() {
  const id = Number(useParams().id);
  const workspace = useQuery({ queryKey: ["workspace", id], queryFn: () => api.getWorkspace(id) });

  if (workspace.isPending) return <p className="muted">Loading…</p>;
  if (workspace.isError) return <p className="error-text">{workspace.error.message}</p>;

  return (
    <>
      <header className="page-header">
        <p className="breadcrumb">
          <Link to="/workspaces">Workspaces</Link> / {workspace.data.name}
        </p>
        <h1>{workspace.data.name}</h1>
      </header>
      <Dropzone workspaceId={id} />
      <DatasetTable workspaceId={id} />
    </>
  );
}

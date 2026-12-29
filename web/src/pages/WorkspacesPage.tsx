import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderKanban, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { api } from "../api/client";
import { formatDate } from "../format";

export function WorkspacesPage() {
  const workspaces = useQuery({ queryKey: ["workspaces"], queryFn: api.listWorkspaces });

  return (
    <>
      <header className="page-header">
        <div className="title-row">
          <h1>Workspaces</h1>
          <div className="page-actions">
            <NewWorkspace />
          </div>
        </div>
        <p className="muted">Shared spaces for a response: its datasets, and later its insights.</p>
      </header>

      {workspaces.isPending && <p className="muted">Loading…</p>}
      {workspaces.isError && <p className="error-text">{workspaces.error.message}</p>}
      {workspaces.data?.length === 0 && (
        <div className="empty-state">
          <FolderKanban size={28} strokeWidth={1.5} />
          <p>No workspaces yet</p>
          <p className="muted small">Create one to group datasets for a team or a response.</p>
        </div>
      )}
      {!!workspaces.data?.length && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {workspaces.data.map((w) => (
                <tr key={w.id}>
                  <td>
                    <Link to={`/workspaces/${w.id}`}>{w.name}</Link>
                  </td>
                  <td className="muted">{formatDate(w.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function NewWorkspace() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: api.createWorkspace,
    onSuccess: async (workspace) => {
      await queryClient.invalidateQueries({ queryKey: ["workspaces"] });
      navigate(`/workspaces/${workspace.id}`);
    },
  });

  if (!open) {
    return (
      <button className="button" onClick={() => setOpen(true)}>
        <Plus size={16} /> New workspace
      </button>
    );
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate(name.trim());
  };
  return (
    <form className="inline-form" onSubmit={submit}>
      <input
        autoFocus
        placeholder="Workspace name"
        value={name}
        onChange={(e) => setName(e.target.value)}
        maxLength={100}
        required
      />
      <button className="button" disabled={create.isPending}>
        Create
      </button>
      <button type="button" className="button button-quiet" onClick={() => setOpen(false)}>
        Cancel
      </button>
      {create.isError && <span className="error-text">{create.error.message}</span>}
    </form>
  );
}

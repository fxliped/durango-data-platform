import { getAccessToken } from "../auth";
import type { components } from "./schema";

export type User = components["schemas"]["UserRead"];
export type Workspace = components["schemas"]["WorkspaceRead"];
export type Upload = components["schemas"]["DataUploadRead"];
export type UploadDetail = components["schemas"]["DatasetDetail"];
export type UploadInitResponse = components["schemas"]["UploadInitResponse"];
export type Preview = components["schemas"]["DatasetPreview"];
export type UploadStatus = Upload["status"];
export type Extraction = components["schemas"]["ExtractionRead"];
export type ExtractionUpdate = components["schemas"]["ExtractionUpdate"];

const API_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

let onUnauthorized: () => void = () => {};
/** App registers what to do when the API rejects our token (show sign-in). */
export function setUnauthorizedHandler(handler: () => void) {
  onUnauthorized = handler;
}

/** Every API call goes through here: base URL, token, JSON, and errors in one place. */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getAccessToken();
  const resp = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token && { Authorization: `Bearer ${token}` }),
      ...init?.headers,
    },
  });
  if (!resp.ok) {
    if (resp.status === 401) onUnauthorized();
    const body = await resp.json().catch(() => ({}));
    const detail = typeof body.detail === "string" ? body.detail : resp.statusText;
    throw new ApiError(resp.status, detail);
  }
  return resp.json() as Promise<T>;
}

const json = (body: unknown) => JSON.stringify(body);

export const api = {
  me: () => request<User>("/api/me"),

  listWorkspaces: () => request<Workspace[]>("/api/workspaces"),
  getWorkspace: (id: number) => request<Workspace>(`/api/workspaces/${id}`),
  createWorkspace: (name: string) =>
    request<Workspace>("/api/workspaces", { method: "POST", body: json({ name }) }),

  /** Your uploads, or everything in one workspace. */
  listUploads: (workspaceId?: number) =>
    request<Upload[]>(workspaceId === undefined ? "/api/uploads" : `/api/uploads?workspace_id=${workspaceId}`),
  getUpload: (id: number) => request<UploadDetail>(`/api/uploads/${id}`),
  preview: (id: number, limit: number, offset: number) =>
    request<Preview>(`/api/uploads/${id}/preview?limit=${limit}&offset=${offset}`),
  downloadUrl: (id: number) => request<{ url: string; expires_in: number }>(`/api/uploads/${id}/download`),
  initUpload: (file: File, workspaceId?: number) =>
    request<UploadInitResponse>("/api/uploads", {
      method: "POST",
      body: json({ filename: file.name, size_bytes: file.size, workspace_id: workspaceId ?? null }),
    }),
  completeUpload: (id: number) => request<Upload>(`/api/uploads/${id}/complete`, { method: "POST" }),

  /** What AI read from an image upload (404 if it wasn't run). */
  getExtraction: (id: number) => request<Extraction>(`/api/uploads/${id}/extraction`),
  saveExtraction: (id: number, table: ExtractionUpdate) =>
    request<Extraction>(`/api/uploads/${id}/extraction`, { method: "PUT", body: json(table) }),
  approveExtraction: (id: number) =>
    request<Extraction>(`/api/uploads/${id}/extraction/approve`, { method: "POST" }),
};

/** The server is still working on it, so the UI should keep polling.
 *  ("pending" is excluded: only the uploading browser can move it forward.) */
export const isInFlight = (status: UploadStatus) => status === "uploaded" || status === "processing";
